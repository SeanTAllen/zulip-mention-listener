# Dot-source this file from the interactive PowerShell profile.
function global:codex {
    if ($MyInvocation.ExpectingInput) { $input | codex.exe @args; return }
    $launcher = Join-Path $PSScriptRoot 'zulip-codex.exe'
    if (![Console]::IsInputRedirected -and ![Console]::IsOutputRedirected -and
        ($args.Count -eq 0 -or ($args.Count -eq 2 -and $args[0] -ceq 'resume' -and
         $args[1] -match '^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$'))) {
        & $launcher @args
    } else {
        & codex.exe @args
    }
}

function global:claude {
    if ($MyInvocation.ExpectingInput) { $input | claude.exe @args; return }
    $resume = @('-r', '--resume')
    if (![Console]::IsInputRedirected -and ![Console]::IsOutputRedirected -and
        ($args.Count -eq 0 -or ($args.Count -eq 1 -and $args[0] -cin @('-c', '--continue', '-r', '--resume')) -or
         ($args.Count -eq 2 -and $args[0] -cin $resume -and !$args[1].StartsWith('-')))) {
        $thread = $env:CODEX_THREAD_ID
        try {
            Remove-Item Env:CODEX_THREAD_ID -ErrorAction SilentlyContinue
            & claude.exe --plugin-dir (Split-Path $PSScriptRoot -Parent) @args
        } finally {
            $env:CODEX_THREAD_ID = $thread
        }
    } else {
        & claude.exe @args
    }
}

if (($env:PATH -split ';') -notcontains $PSScriptRoot) {
    $env:PATH += ';' + $PSScriptRoot
}
