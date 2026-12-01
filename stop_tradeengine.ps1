# TradeEngine Stop Script
Write-Host "======================================================================" -ForegroundColor Red
Write-Host "  Stopping All TradeEngine Services (Bot & UI)..." -ForegroundColor Red
Write-Host "======================================================================" -ForegroundColor Red
Write-Host ""

python run.py --stop
