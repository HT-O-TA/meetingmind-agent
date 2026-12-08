$host.UI.RawUI.WindowTitle = 'MeetingMind Local Acceptance Recording'
Set-Location F:/project/meetingmind-agent
$python = './.conda/meetingmind-gpu/python.exe'
function Show($line) { Write-Host $line -ForegroundColor Cyan }
Show 'MeetingMind | Local acceptance | synthetic meeting and Jira policy fixture'
Start-Sleep -Seconds 7
Show '[1/3] HTTP upload, indexing and cited answer'
& $python scripts/run_local_acceptance.py --output artifacts/one-minute-http.json
if ($LASTEXITCODE -ne 0) { Write-Host 'HTTP rehearsal failed'; Start-Sleep -Seconds 70; exit 1 }
Start-Sleep -Seconds 8
Set-Location backend
$env:PYTHONPATH='.'
Show '[2/3] Jira write policy before and after confirmation (no external write)'
& ../.conda/meetingmind-gpu/python.exe scripts/demo_tool_confirmation.py --output ../artifacts/one-minute-confirmation.json
if ($LASTEXITCODE -ne 0) { Start-Sleep -Seconds 70; exit 1 }
Start-Sleep -Seconds 7
Show '[3/3] PostgreSQL audit persistence, replay and idempotency'
& ../.conda/meetingmind-gpu/python.exe -m pytest -q tests/integration/test_tool_audit_postgres.py
if ($LASTEXITCODE -eq 0) { Show 'DONE | All three independent local evidence steps passed' }
Start-Sleep -Seconds 65
