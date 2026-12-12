"""Inspect a complete case and show the destination selected for each attachment."""

import argparse
import getpass
import json
import os
import sys
from pathlib import Path
from zipfile import BadZipFile

from .claim_reader import ClaimError, read_supabase, read_zip, route_evidence
from .supabase_client import SupabaseClient, SupabaseError


def _authenticated_client() -> SupabaseClient:
    url = os.environ.get("SUPABASE_URL") or os.environ.get("VITE_SUPABASE_URL")
    key = (
        os.environ.get("SUPABASE_PUBLISHABLE_KEY")
        or os.environ.get("SUPABASE_ANON_KEY")
        or os.environ.get("VITE_SUPABASE_PUBLISHABLE_KEY")
        or os.environ.get("VITE_SUPABASE_ANON_KEY")
    )
    if not url or not key:
        raise ClaimError("Set SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY for a development project.")
    token = os.environ.get("SUPABASE_ACCESS_TOKEN")
    client = SupabaseClient(url, key, token)
    if not token:
        email = os.environ.get("SUPABASE_EMAIL")
        password = os.environ.get("SUPABASE_PASSWORD")
        if sys.stdin.isatty():
            email = email or input("Investigator email: ")
            password = password or getpass.getpass("Investigator password: ")
        if not email or not password:
            raise ClaimError("Provide an investigator access token or sign in with an investigator account.")
        client.sign_in(email, password)
    return client


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--claim-id", help="Submitted case UUID or investigator-visible claim reference")
    source.add_argument("--zip", type=Path, help="Portable claim package from the investigator workspace")
    parser.add_argument("--reference", action="store_true",
                        help="Treat the claim ID as a readable reference, even if it looks like a UUID")
    args = parser.parse_args()
    if args.reference and not args.claim_id:
        parser.error("--reference requires --claim-id")
    try:
        if args.zip:
            case = read_zip(args.zip)
        else:
            case = read_supabase(_authenticated_client(), args.claim_id, by_reference=args.reference)
        routes = []
        for evidence in case.attachments:
            routes.append({
                "attachment_id": evidence.metadata["attachment_id"],
                "filename": evidence.metadata["filename"],
                "category": evidence.metadata["category"],
                "mime_type": evidence.metadata["mime_type"],
                "sha256_verified": evidence.sha256_verified,
                **route_evidence(evidence),
            })
        print(json.dumps({
            "case": case.manifest,
            "catalog_contract_sha256_verified": (
                case.policy_contract.sha256_verified if case.policy_contract else None
            ),
            "routes": routes,
        }, ensure_ascii=True, indent=2))
    except (ClaimError, SupabaseError, BadZipFile, OSError) as exc:
        print(f"Claim inspection failed: {exc}", file=sys.stderr)
        return 1
    except (KeyError, ValueError, TypeError) as exc:
        print(f"Claim inspection failed: invalid claim or file metadata ({type(exc).__name__}).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
