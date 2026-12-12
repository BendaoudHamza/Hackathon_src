"""Read VeriClaim data under an investigator's Supabase session."""

from __future__ import annotations

from base64 import urlsafe_b64decode
from http.client import HTTPException
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

_REQUEST_TIMEOUT = 30
_JSON_LIMIT = 50 * 1024 * 1024
_TOKEN_LIMIT = 64 * 1024
_HEADER_VALUE = re.compile(r"[!-~]+\Z")
_JWT = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\Z")
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]*\Z")


class SupabaseError(RuntimeError):
    """A configuration, authentication, transport, or API failure."""

    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


class _NoRedirects(HTTPRedirectHandler):
    """Keep the credentials on the configured project origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _matches_role(token: str, role: str) -> bool:
    # This local check rejects accidentally supplied admin keys or tokens.
    # Supabase verifies the signature and authorization for every request.
    if not _JWT.fullmatch(token):
        return False
    payload = token.split(".")[1]
    try:
        claims = json.loads(urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except ValueError:
        return False
    return isinstance(claims, dict) and claims.get("role") == role


def _is_loopback(hostname: str) -> bool:
    if hostname.lower() == "localhost":
        return True
    try:
        return ip_address(hostname).is_loopback
    except ValueError:
        return False


def _project_origin(project_url: str) -> str:
    project_url = project_url.strip()
    try:
        if any(character.isspace() or ord(character) < 32 for character in project_url):
            raise ValueError
        parts = urlsplit(project_url)
        port = parts.port
    except ValueError:
        raise SupabaseError("The Supabase project URL is invalid.") from None
    hostname = parts.hostname
    if (
        hostname is None
        or parts.username is not None
        or parts.password is not None
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
        or port == 0
        or "\\" in parts.netloc
    ):
        raise SupabaseError("Use the Supabase project origin without a path or credentials.")
    if parts.scheme != "https" and not (parts.scheme == "http" and _is_loopback(hostname)):
        raise SupabaseError("Use HTTPS for Supabase. HTTP is supported on loopback only.")
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def _investigator_token(token: str) -> str:
    token = token.strip()
    if not _matches_role(token, "authenticated"):
        raise SupabaseError("Supply a signed-in investigator's access token.")
    return token


def _storage_segment(segment: str) -> str:
    if not segment or segment in {".", ".."} or "/" in segment or "\\" in segment:
        raise SupabaseError("A Storage path segment is invalid.")
    return quote(segment, safe="")


class _ProjectClient:
    def select(
        self, table: str, columns: str = "*", **filters: str
    ) -> list[dict[str, Any]]:
        if not _IDENTIFIER.fullmatch(table):
            raise SupabaseError("The Supabase table name is invalid.")
        query = urlencode([("select", columns), *filters.items()])
        rows = self._json(f"/rest/v1/{table}?{query}", f"read {table}")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise SupabaseError(f"Supabase returned an invalid list of {table} rows.")
        return rows

    def download(self, bucket: str, path: str, *, max_bytes: int = 20 * 1024 * 1024) -> bytes:
        if max_bytes <= 0:
            raise SupabaseError("The maximum download size must be positive.")
        object_path = "/".join(_storage_segment(segment) for segment in path.split("/"))
        endpoint = f"/storage/v1/object/authenticated/{_storage_segment(bucket)}/{object_path}"
        return self._request(endpoint, "download a private attachment", max_bytes)

    def _json(
        self,
        endpoint: str,
        operation: str,
        *,
        limit: int = _JSON_LIMIT,
        body: bytes | None = None,
        authenticated: bool = True,
    ) -> Any:
        data = self._request(
            endpoint,
            operation,
            limit,
            body=body,
            authenticated=authenticated,
            accept="application/json",
        )
        try:
            return json.loads(data)
        except ValueError:
            raise SupabaseError(f"Supabase returned invalid JSON while trying to {operation}.") from None

    def _request(
        self,
        endpoint: str,
        operation: str,
        limit: int,
        *,
        body: bytes | None = None,
        authenticated: bool = True,
        accept: str = "*/*",
    ) -> bytes:
        headers = {"apikey": self._api_key, "Accept": accept}
        if authenticated:
            bearer = self._bearer()
            if bearer:
                headers["Authorization"] = f"Bearer {bearer}"
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(self._origin + endpoint, data=body, headers=headers)
        try:
            with self._opener.open(request, timeout=_REQUEST_TIMEOUT) as response:
                data = response.read(limit + 1)
        except HTTPError as error:
            status = error.code
            error.close()
            if 300 <= status < 400:
                detail = "Verify the configured project URL."
            elif operation == "sign in" and status in {400, 401, 403}:
                detail = "Check the project key and the investigator credentials."
            elif status == 401:
                detail = "Verify the project key and sign in again."
            elif status == 403:
                detail = "The investigator does not have access."
            elif status == 429:
                detail = "Retry after the Supabase rate limit clears."
            else:
                detail = ""
            message = f"Could not {operation}. Supabase returned HTTP {status}."
            raise SupabaseError(f"{message} {detail}".rstrip(), status=status) from None
        except (URLError, OSError, HTTPException):
            raise SupabaseError(f"Could not {operation}. Check the Supabase connection.") from None
        if len(data) > limit:
            raise SupabaseError(f"Could not {operation}. The response exceeds {limit} bytes.")
        return data


class SupabaseClient(_ProjectClient):
    """Fetch case data with a publishable key and an authenticated user JWT."""

    def __init__(
        self,
        project_url: str,
        publishable_key: str,
        access_token: str | None = None,
    ):
        self._origin = _project_origin(project_url)
        publishable_key = publishable_key.strip()
        is_publishable = (
            publishable_key.startswith("sb_publishable_")
            and len(publishable_key) > len("sb_publishable_")
            and bool(_HEADER_VALUE.fullmatch(publishable_key))
        )
        if not is_publishable and not _matches_role(publishable_key, "anon"):
            raise SupabaseError("Supply the project's publishable key or legacy anon key.")
        self._api_key = publishable_key
        self._access_token = _investigator_token(access_token) if access_token is not None else None
        self._opener = build_opener(_NoRedirects())

    def sign_in(self, email: str, password: str) -> None:
        self._access_token = None
        if not email.strip() or not password:
            raise SupabaseError("An investigator email address and password are required.")
        body = json.dumps({"email": email.strip(), "password": password}).encode("utf-8")
        response = self._json(
            "/auth/v1/token?grant_type=password",
            "sign in",
            limit=_TOKEN_LIMIT,
            body=body,
            authenticated=False,
        )
        token = response.get("access_token") if isinstance(response, dict) else None
        if not isinstance(token, str):
            raise SupabaseError("Supabase Auth did not return an investigator access token.")
        self._access_token = _investigator_token(token)


    def _bearer(self) -> str:
        if self._access_token is None:
            raise SupabaseError("Sign in as an investigator before reading a case.")
        return self._access_token


class SupabaseWorker(_ProjectClient):
    """Server-only access for processing a known claim and committing evidence."""

    def __init__(self, project_url: str, secret_key: str):
        self._origin = _project_origin(project_url)
        secret_key = secret_key.strip()
        is_secret = (secret_key.startswith("sb_secret_") and len(secret_key) > len("sb_secret_")
                     and bool(_HEADER_VALUE.fullmatch(secret_key)))
        self._legacy = _matches_role(secret_key, "service_role")
        if not is_secret and not self._legacy:
            raise SupabaseError("Set a server-only Supabase secret key for the evidence worker.")
        self._api_key = secret_key
        self._opener = build_opener(_NoRedirects())

    def _bearer(self) -> str | None:
        return self._api_key if self._legacy else None

    @classmethod
    def from_environment(cls) -> SupabaseWorker:
        from dotenv import dotenv_values

        root = Path(__file__).resolve().parents[1]
        options = dotenv_values(root / ".env", interpolate=False)
        frontend = dotenv_values(root / "frontend/.env.local", interpolate=False)
        url = (os.environ.get("SUPABASE_URL") or options.get("SUPABASE_URL")
               or os.environ.get("VITE_SUPABASE_URL") or frontend.get("VITE_SUPABASE_URL"))
        key = (os.environ.get("SUPABASE_SECRET_KEY") or options.get("SUPABASE_SECRET_KEY")
               or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or options.get("SUPABASE_SERVICE_ROLE_KEY"))
        if not url or not key:
            raise SupabaseError("Set SUPABASE_URL and the server-only SUPABASE_SECRET_KEY in the repository root .env.")
        return cls(url, key)

    def _rpc(self, operation: str, name: str, parameters: dict) -> Any:
        return self._json(
            "/rest/v1/rpc/" + name, operation, limit=_TOKEN_LIMIT,
            body=json.dumps(parameters, allow_nan=False).encode("utf-8"),
        )

    def take_evidence_job(self, claim_id: str | None = None) -> dict | None:
        result = self._rpc("take a queued extraction", "take_evidence_job", {"p_claim_id": claim_id})
        if not isinstance(result, list) or len(result) > 1 or (result and not isinstance(result[0], dict)):
            raise SupabaseError("Supabase returned an invalid job lease.")
        return result[0] if result else None

    def complete_evidence_job(self, lease_token: str, run: dict) -> dict:
        result = self._rpc("complete the evidence job", "complete_evidence_job",
                           {"p_claim_id": run["claim_uuid"], "p_lease_token": lease_token, "p_run": run})
        return self._read_back_job(result, run)

    def complete_evidence_job_with_decision(self, lease_token: str, run: dict, decision: dict) -> dict:
        """Commit the observations, the decision findings and the investigation in one transaction."""
        result = self._rpc("complete the evidence job with its decision", "complete_evidence_job_with_decision",
                           {"p_claim_id": run["claim_uuid"], "p_lease_token": lease_token,
                            "p_run": run, "p_decision": decision})
        return self._read_back_job(result, run) | {"decision": self._read_back_decision(run, decision)}

    def record_claim_decision(self, run: dict, decision: dict) -> dict:
        """Store a decision for a run whose observations are already committed."""
        result = self._rpc("save the claim decision", "record_claim_decision",
                           {"p_claim_id": run["claim_uuid"], "p_run_id": run["run_id"], "p_decision": decision})
        if result != run["run_id"]:
            raise SupabaseError("Supabase did not confirm the claim decision.")
        return self._read_back_decision(run, decision)

    def _read_back_job(self, result: Any, run: dict) -> dict:
        stored = self._read_back_evidence(result, run)
        jobs = self.select("evidence_jobs", "status,run_id,document_routes", claim_id=f"eq.{run['claim_uuid']}")
        if jobs != [{"status": "completed", "run_id": run["run_id"], "document_routes": run["document_routes"]}]:
            raise SupabaseError("The completed job and its document routes could not be verified.")
        return stored | {"document_routes": jobs[0]["document_routes"]}

    def _read_back_decision(self, run: dict, decision: dict) -> dict:
        expected = decision["investigation"]
        rows = self.select("investigations", "status,result", claim_id=f"eq.{run['claim_uuid']}")
        stored = rows[0]["result"] if len(rows) == 1 else None
        keys = ("coverage_decision", "route", "fraud_risk", "citations")
        if (len(rows) != 1 or rows[0]["status"] != expected["status"]
                or (stored is None) != (expected["result"] is None)
                or (stored is not None and any(stored.get(key) != expected["result"][key] for key in keys))):
            raise SupabaseError("The stored investigation does not match the claim decision.")
        findings = self.select("evidence", "evidence_id", run_id=f"eq.{run['run_id']}", kind="eq.finding")
        if {row["evidence_id"] for row in findings} != {item["evidence_id"] for item in decision["findings"]}:
            raise SupabaseError("The stored findings do not match the claim decision.")
        return rows[0]

    def fail_evidence_job(self, claim_id: str, lease_token: str) -> None:
        self._rpc("release the failed extraction lease", "fail_evidence_job",
                  {"p_claim_id": claim_id, "p_lease_token": lease_token})

    def publish_evidence(self, run: dict) -> dict:
        result = self._rpc("save the evidence run", "publish_evidence_run",
                           {"p_claim_id": run["claim_uuid"], "p_run": run})
        return self._read_back_evidence(result, run)

    def _read_back_evidence(self, result: Any, run: dict) -> dict:
        if result != run["run_id"]:
            raise SupabaseError("Supabase did not confirm the submitted evidence run.")
        run_rows = self.select("investigation_runs", "run_id,claim_id,issues", run_id=f"eq.{run['run_id']}")
        if run_rows != [{"run_id": run["run_id"], "claim_id": run["claim_uuid"], "issues": run["issues"]}]:
            raise SupabaseError("The stored evidence run could not be verified.")
        fields = tuple(run["evidence"][0])
        # Decision findings can share the run, so compare the extraction's observations only.
        stored = self.select("evidence", ",".join(fields), run_id=f"eq.{run['run_id']}", kind="eq.observation")
        records = {row["evidence_id"]: row for row in stored}
        if len(stored) != len(run["evidence"]) or any(
            records.get(item["evidence_id"]) != item for item in run["evidence"]
        ):
            raise SupabaseError("The stored observations do not match the validated evidence run.")
        return run | {"evidence": [records[item["evidence_id"]] for item in run["evidence"]],
                      "issues": run_rows[0]["issues"]}
