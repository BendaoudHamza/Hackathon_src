$ImagePath = $env:VERICLAIM_OCR_IMAGE
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$streamType = [Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$writerType = [Windows.Storage.Streams.DataWriter,Windows.Storage.Streams,ContentType=WindowsRuntime]
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$bitmapType = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$ocrType = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$resultType = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$complete = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetGenericArguments().Count -eq 1
} | Select-Object -First 1

function Resolve-WinRt($operation, [Type] $resultType) {
  $task = $complete.MakeGenericMethod($resultType).Invoke($null, @($operation))
  $task.GetAwaiter().GetResult()
}

$language = $ocrType::AvailableRecognizerLanguages | Where-Object LanguageTag -Like 'fr*' | Select-Object -First 1
if (-not $language) { throw 'Install the French Windows OCR language or choose PaddleOCR.' }
$engine = $ocrType::TryCreateFromLanguage($language)
$stream = $streamType::new()
$writer = $writerType::new($stream)
try {
  $writer.WriteBytes([System.IO.File]::ReadAllBytes($ImagePath))
  $null = Resolve-WinRt ($writer.StoreAsync()) ([uint32])
  $null = $writer.DetachStream()
} finally {
  $writer.Dispose()
}
$stream.Seek(0)
$bitmap = $null
try {
  $decoder = Resolve-WinRt ($decoderType::CreateAsync($stream)) $decoderType
  if ([Math]::Max($decoder.PixelWidth, $decoder.PixelHeight) -gt $ocrType::MaxImageDimension) {
    throw 'The scan exceeds the Windows OCR image limit.'
  }
  $bitmap = Resolve-WinRt ($decoder.GetSoftwareBitmapAsync()) $bitmapType
  $result = Resolve-WinRt ($engine.RecognizeAsync($bitmap)) $resultType
  $lines = @(foreach ($line in $result.Lines) {
    if ($line.Words.Count -eq 0) { continue }
    $words = @($line.Words | ForEach-Object { $_.BoundingRect })
    $left = ($words | ForEach-Object X | Measure-Object -Minimum).Minimum
    $top = ($words | ForEach-Object Y | Measure-Object -Minimum).Minimum
    $right = ($words | ForEach-Object { $_.X + $_.Width } | Measure-Object -Maximum).Maximum
    $bottom = ($words | ForEach-Object { $_.Y + $_.Height } | Measure-Object -Maximum).Maximum
    @{
      text = $line.Text
      bbox = @(($left / $decoder.PixelWidth), ($top / $decoder.PixelHeight),
               (($right - $left) / $decoder.PixelWidth), (($bottom - $top) / $decoder.PixelHeight))
    }
  })
  ConvertTo-Json -InputObject $lines -Compress -Depth 4
} finally {
  if ($bitmap) { $bitmap.Dispose() }
  $stream.Dispose()
}
