# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

param([string]$OutputDirectory = "")

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$repositoryRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $OutputDirectory = Join-Path $env:LOCALAPPDATA "gxworks-agent\gxworks3-adapter\v1"
}
$resolvedOutput = [IO.Path]::GetFullPath($OutputDirectory)
$repositoryPrefix = $repositoryRoot.TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
if ($resolvedOutput.StartsWith($repositoryPrefix, [StringComparison]::OrdinalIgnoreCase) -or
    $resolvedOutput.Equals($repositoryRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "The GX Works3 adapter must be built outside the project directory."
}
# Reject redirected output directories so a junction cannot send the build into the repository.
for ($folder = [IO.DirectoryInfo]::new($resolvedOutput); $null -ne $folder; $folder = $folder.Parent) {
    if ($folder.Exists -and ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "The GX Works3 adapter output directory must not use a reparse point."
    }
}
$compiler = Join-Path $env:WINDIR "Microsoft.NET\Framework\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) { throw "A .NET Framework x86 C# compiler was not found." }
New-Item -ItemType Directory -Path $resolvedOutput -Force | Out-Null
$executable = Join-Path $resolvedOutput "PlcAi.GxWorks3Adapter.exe"
$existing = Get-Item -LiteralPath $executable -ErrorAction SilentlyContinue
if ($null -ne $existing -and ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw "The GX Works3 adapter output file must not use a reparse point."
}
& $compiler /nologo /target:exe /platform:x86 /unsafe /optimize+ "/out:$executable" `
    /reference:System.Web.Extensions.dll `
    (Join-Path $repositoryRoot "native_adapters\GxWorks3Adapter.cs") `
    (Join-Path $repositoryRoot "native_adapters\GxWorks3ComBridge.cs") `
    (Join-Path $repositoryRoot "native_adapters\GxWorks3TypeLibContract.cs") `
    (Join-Path $repositoryRoot "native_adapters\WindowsNativeMetadata.cs")
if ($LASTEXITCODE -ne 0) { throw "GX Works3 adapter compilation failed with exit code $LASTEXITCODE." }
Write-Output $executable
