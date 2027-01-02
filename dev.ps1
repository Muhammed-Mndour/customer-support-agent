# Short commands for the local database.
#   .\dev.ps1 up      start Postgres in the background and wait until it answers
#   .\dev.ps1 down    stop it (the data stays in the volume)
#   .\dev.ps1 logs    follow Postgres logs (Ctrl+C to stop watching)
#   .\dev.ps1 psql    open a SQL prompt inside the database (\q to leave)
#   .\dev.ps1 status  is it running?
#   .\dev.ps1 seed    create/update the tables, then reset them to the fake store data
#   .\dev.ps1 ingest  read docs/policies/ into the table the agent searches
#   .\dev.ps1 help    list these commands

param(
    [Parameter(Position = 0)]
    [ValidateSet("up", "down", "logs", "psql", "status", "seed", "ingest", "help")]
    [string]$Command = "help"
)

$ErrorActionPreference = "Stop"

if ($Command -eq "help") {
    Write-Host @"
dev up      start Postgres in the background and wait until it answers
dev down    stop it (the data stays in the volume)
dev status  is it running?
dev seed    create/update the tables (alembic), then reset them to the fake store data
dev ingest  read docs/policies/ into the table the agent searches (only what changed)
dev logs    follow Postgres logs (Ctrl+C to stop watching)
dev psql    open a SQL prompt inside the database (\q to leave)
dev help    this list
"@
    return
}
Set-Location $PSScriptRoot   # run from the project folder, wherever it was called from

# Docker Desktop adds docker to PATH, but a terminal opened before the install
# doesn't see it yet: fall back to its default install folder.
$docker = (Get-Command docker -ErrorAction SilentlyContinue).Source
if (-not $docker) { $docker = "C:\Program Files\Docker\Docker\resources\bin\docker.exe" }
if (-not (Test-Path $docker)) { throw "Docker is not installed (or not on PATH)." }
# docker calls helper programs from its own folder (e.g. docker-credential-desktop)
$env:Path = "$(Split-Path $docker);$env:Path"

switch ($Command) {
    "up" {
        & $docker compose up -d
        if ($LASTEXITCODE -ne 0) { throw "docker compose up failed (is Docker Desktop running?)" }
        Write-Host "Waiting for Postgres to accept connections" -NoNewline
        for ($i = 0; $i -lt 60; $i++) {
            $state = & $docker inspect --format "{{.State.Health.Status}}" support-db
            if ($state -eq "healthy") { Write-Host "`nPostgres is ready on 127.0.0.1:5432"; return }
            Write-Host "." -NoNewline
            Start-Sleep -Seconds 1
        }
        throw "Postgres did not become ready in 60 s. Try: .\dev.ps1 logs"
    }
    "down"   { & $docker compose down }
    "logs"   { & $docker compose logs -f db }
    "psql"   { & $docker exec -it support-db psql -U support -d support }
    "status" { & $docker compose ps }
    "seed" {
        python -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) { throw "alembic upgrade failed (is the database up? try: dev up)" }
        python seed.py
    }
    "ingest" {
        python -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) { throw "alembic upgrade failed (is the database up? try: dev up)" }
        python ingest.py
    }
}
