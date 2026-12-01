param([Parameter(Mandatory = $true)][string]$Server)
$ErrorActionPreference = 'Stop'
$destination = Join-Path $PSScriptRoot '.env'
if (Test-Path -LiteralPath $destination) { throw 'android/.env already exists.' }

$remote = @'
set -eu
containers=$(docker ps -q --filter label=com.docker.compose.service=bot)
selected=''
for id in $containers; do
    if docker exec "$id" test -f /app/bot/services/gifts.py && docker exec "$id" test -f /app/bot/services/usernames.py; then
        if [ -n "$selected" ]; then echo "Multiple matching bots found." >&2; exit 1; fi
        selected=$id
    fi
done
if [ -z "$selected" ]; then echo "Running Esgram bot container not found." >&2; exit 1; fi
docker exec "$selected" printenv API_ID API_HASH
'@
# Encode the command (which contains no credentials) to preserve quoting on Windows.
$command = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($remote.Replace("`r", '')))
$pair = @(& ssh.exe -T $Server "echo $command | base64 -d | sh")
if ($LASTEXITCODE -ne 0) { throw 'Could not read the app keys from the server.' }
if ($pair.Count -ne 2 -or $pair[0] -cnotmatch '^[1-9][0-9]{0,9}$' -or
    [long]$pair[0] -gt 2147483647 -or $pair[1] -cnotmatch '^[0-9a-fA-F]{32}$') {
    throw 'Unexpected app credentials. No file was written.'
}
$bytes = [Text.Encoding]::ASCII.GetBytes("API_ID=$($pair[0])`nAPI_HASH=$($pair[1])`n")
$stream = [IO.File]::Open($destination, 'CreateNew', 'Write', 'None')
try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
Write-Host 'OK: android/.env'
