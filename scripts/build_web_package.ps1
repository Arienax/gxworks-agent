# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

param(
    [string]$Python = "python",
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [string]$ResourceRoot = ""
)
$ErrorActionPreference = "Stop"
$repositoryRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
if ([string]::IsNullOrWhiteSpace($ResourceRoot)) { $ResourceRoot = $repositoryRoot }
& $Python (Join-Path $PSScriptRoot "build_release.py") --component full --output $OutputDirectory --resource-root $ResourceRoot
if ($LASTEXITCODE -ne 0) { throw "Executable package build failed." }
