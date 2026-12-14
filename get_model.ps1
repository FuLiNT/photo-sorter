# Downloads the SigLIP 2 files used for visual search (about 790 MB, Apache-2.0).
# Usage: .\get_model.ps1            -> .\models\siglip2 (running from source)
#        .\get_model.ps1 -Target <folder of PhotoSorter.exe>
param([string]$Target = $PSScriptRoot)
$ErrorActionPreference = "Stop"
$revision = "dedd1e35000301332db9d8d769b3c0f9d5af72ad"
$base = "https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/$revision"
$folder = Join-Path $Target "models\siglip2"
New-Item -ItemType Directory -Force $folder | Out-Null
foreach ($file in "onnx/vision_model_fp16.onnx", "onnx/text_model_fp16.onnx", "tokenizer.json") {
    $out = Join-Path $folder (Split-Path $file -Leaf)
    if (Test-Path $out) { continue }
    Write-Host "Downloading $file"
    curl.exe -fL --retry 3 -o "$out.part" "$base/$file"
    if ($LASTEXITCODE) { throw "Download failed: $file" }
    Move-Item "$out.part" $out
}
Write-Host "Model ready in $folder"
