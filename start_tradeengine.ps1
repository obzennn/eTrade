# TradeEngine Native PowerShell Launcher (Single Terminal 24/7)
$Host.UI.RawUI.WindowTitle = "TradeEngine (Single Terminal 24/7)"
Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host "  TradeEngine: Launching Autonomous AI Trading Council (Single Terminal)..." -ForegroundColor Cyan
Write-Host "  Mode: Single Terminal (Browser UI can be closed anytime)" -ForegroundColor Cyan
Write-Host "======================================================================" -ForegroundColor Cyan
Write-Host ""

python run.py
