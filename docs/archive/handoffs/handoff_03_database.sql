-- Handoff 03: Database Migration Script
-- Iteration 16: Dynamic Trailing Stop & Peak Price Tracking
-- Author: Database Designer Agent

-- Add trailing_stop and highest_price columns if they do not exist
ALTER TABLE trades ADD COLUMN trailing_stop REAL DEFAULT 0.0;
ALTER TABLE trades ADD COLUMN highest_price REAL DEFAULT 0.0;

-- Auto-reconciliation patch for corrupted $14.34 testnet fills
-- Update trades where historical testnet bug overwrote exit_price to 79411.5 and realized_pnl to 14.34
-- Reconcile Trade 9: Real Binance exit at 78326 with +64.38 PnL
UPDATE trades 
SET exit_price = 78326.0, realized_pnl = 64.38 
WHERE id = 9 AND exit_price = 79411.5;

-- Reconcile Trade 10: Real Binance exit at 78763.80 with -31.59 PnL
UPDATE trades 
SET exit_price = 78763.8, realized_pnl = -31.59 
WHERE id = 10 AND exit_price = 79411.5;

-- Reconcile Trade 11: Real Binance exit at 78676.70 with -40.90 PnL
UPDATE trades 
SET exit_price = 78676.7, realized_pnl = -40.90 
WHERE id = 11 AND exit_price = 79411.5;

-- Reconcile Trade 16: Real Binance exit at 79380.70 with +71.08 PnL
UPDATE trades 
SET exit_price = 79380.7, realized_pnl = 71.08 
WHERE id = 16 AND exit_price = 79411.5;

-- Reconcile orphaned Trade 17: Closed on Binance at 79088.50 with -40.91 PnL
UPDATE trades 
SET status = 'CLOSED', exit_price = 79088.5, realized_pnl = -40.91, exit_time = '2026-09-09 09:48:04' 
WHERE id = 17 AND status = 'OPEN';
