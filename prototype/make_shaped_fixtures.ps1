param(
    [Parameter(Mandatory)][string]$ReferenceRoot,
    [Parameter(Mandatory)][string]$OutputRoot
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore, WindowsBase
if (Test-Path -LiteralPath $OutputRoot) {
    throw 'Choose a new output folder for the shaped fixtures.'
}

foreach ($language in @('eng', 'hin', 'mar')) {
    $references = @(Get-ChildItem -LiteralPath (Join-Path $ReferenceRoot $language) -Filter 'page_*.txt' -File)
    if ($references.Count -eq 0) { throw "No references found for $language." }
    $folder = Join-Path $OutputRoot $language
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
    $fontName = if ($language -eq 'eng') { 'Arial' } else { 'Nirmala UI' }
    $typeface = [Windows.Media.Typeface]::new($fontName)
    $cultureName = @{ eng = 'en-IN'; hin = 'hi-IN'; mar = 'mr-IN' }[$language]
    $culture = [Globalization.CultureInfo]::GetCultureInfo($cultureName)
    foreach ($reference in $references) {
        $visual = [Windows.Media.DrawingVisual]::new()
        $drawing = $visual.RenderOpen()
        try {
            $drawing.DrawRectangle([Windows.Media.Brushes]::White, $null, [Windows.Rect]::new(0, 0, 1400, 900))
            $y = 80
            foreach ($line in (Get-Content -LiteralPath $reference.FullName -Encoding UTF8)) {
                $formatted = [Windows.Media.FormattedText]::new(
                    $line, $culture, [Windows.FlowDirection]::LeftToRight,
                    $typeface, 32, [Windows.Media.Brushes]::Black, 1.0
                )
                if ($formatted.Width -gt 1260) { throw "Line exceeds the fixture width in $($reference.Name)." }
                $drawing.DrawText($formatted, [Windows.Point]::new(70, $y))
                $y += 75
            }
        } finally {
            $drawing.Close()
        }
        $bitmap = [Windows.Media.Imaging.RenderTargetBitmap]::new(1400, 900, 96, 96, [Windows.Media.PixelFormats]::Pbgra32)
        $bitmap.Render($visual)
        $png = [Windows.Media.Imaging.PngBitmapEncoder]::new()
        $png.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($bitmap))
        $destination = Join-Path $folder ($reference.BaseName + '.png')
        $stream = [IO.File]::Open($destination, [IO.FileMode]::CreateNew)
        try { $png.Save($stream) } finally { $stream.Dispose() }
        Copy-Item -LiteralPath $reference.FullName -Destination $folder
    }
}
