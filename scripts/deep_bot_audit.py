import sqlite3
import json
import sys
import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.backend.config.settings import Config, APP_NAME

sys.stdout.reconfigure(encoding='utf-8')

def main():
    db_path = Config().DB_PATH
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    print("=================================================================")
    print(f"           {APP_NAME.upper()} DEEP SYSTEM & TRADING AUDIT               ")
    print("=================================================================")

    # 1. Trades Analysis
    cur.execute("""
        SELECT 
            COUNT(*) as total_trades,
            SUM(CASE WHEN realized_pnl > 0 THEN 1 ELSE 0 END) as wins,
            SUM(CASE WHEN realized_pnl < 0 THEN 1 ELSE 0 END) as losses,
            SUM(CASE WHEN realized_pnl = 0 OR realized_pnl IS NULL THEN 1 ELSE 0 END) as breakevens,
            ROUND(SUM(CASE WHEN realized_pnl > 0 THEN realized_pnl ELSE 0 END), 2) as gross_win,
            ROUND(SUM(CASE WHEN realized_pnl < 0 THEN ABS(realized_pnl) ELSE 0 END), 2) as gross_loss,
            ROUND(SUM(realized_pnl), 2) as net_realized_pnl,
            ROUND(SUM(commission), 2) as total_commissions,
            ROUND(AVG(CASE WHEN realized_pnl > 0 THEN realized_pnl END), 2) as avg_win,
            ROUND(AVG(CASE WHEN realized_pnl < 0 THEN realized_pnl END), 2) as avg_loss,
            ROUND(MAX(realized_pnl), 2) as largest_win,
            ROUND(MIN(realized_pnl), 2) as largest_loss
        FROM trades 
        WHERE status = 'CLOSED'
    """)
    stats = dict(cur.fetchone())
    win_rate = (stats['wins'] / stats['total_trades'] * 100) if stats['total_trades'] else 0
    non_be_total = (stats['wins'] or 0) + (stats['losses'] or 0)
    win_rate_excl_be = (stats['wins'] / non_be_total * 100) if non_be_total else 0
    payoff_ratio = abs(stats['avg_win'] / stats['avg_loss']) if stats['avg_loss'] else 0
    profit_factor = (stats['gross_win'] / stats['gross_loss']) if stats['gross_loss'] else 0
    expectancy = (stats['net_realized_pnl'] / stats['total_trades']) if stats['total_trades'] else 0

    print(f"\n1. PERFORMANCE METRICS (Total Closed: {stats['total_trades']}):")
    print(f"   - Win Rate       : {win_rate:.1f}% ({stats['wins']} Wins / {stats['losses']} Losses / {stats['breakevens']} BE | Excl. BE: {win_rate_excl_be:.1f}%)")
    print(f"   - Gross Win/Loss : +${stats['gross_win']} / -${stats['gross_loss']}")
    print(f"   - Net PnL        : ${stats['net_realized_pnl']} (Commissions: ${stats['total_commissions']})")
    print(f"   - Net After Comm : ${stats['net_realized_pnl'] - stats['total_commissions']:.2f}")
    print(f"   - Avg Win        : ${stats['avg_win']} | Avg Loss: ${stats['avg_loss']}")
    print(f"   - Payoff Ratio   : {payoff_ratio:.2f}x (Avg Win / Avg Loss)")
    print(f"   - Profit Factor  : {profit_factor:.2f}")
    print(f"   - Expectancy / T : ${expectancy:.2f} per trade")

    # 2. Performance by Symbol
    print("\n2. PERFORMANCE BY SYMBOL:")
    cur.execute("""
        SELECT symbol, 
               COUNT(*) as count,
               SUM(CASE WHEN realized_pnl > 0 THEN 1 ELSE 0 END) as wins,
               ROUND(SUM(realized_pnl), 2) as net_pnl,
               ROUND(AVG(realized_pnl), 2) as avg_pnl
        FROM trades 
        WHERE status = 'CLOSED'
        GROUP BY symbol
    """)
    for r in cur.fetchall():
        sym_wr = (r['wins'] / r['count'] * 100) if r['count'] else 0
        print(f"   - {r['symbol']:<8}: {r['count']:2d} trades | WR: {sym_wr:5.1f}% | Net PnL: ${r['net_pnl']:+7.2f} | Avg: ${r['avg_pnl']:+6.2f}")

    # 3. Performance by Side
    print("\n3. PERFORMANCE BY SIDE (LONG vs SHORT):")
    cur.execute("""
        SELECT side, 
               COUNT(*) as count,
               SUM(CASE WHEN realized_pnl > 0 THEN 1 ELSE 0 END) as wins,
               ROUND(SUM(realized_pnl), 2) as net_pnl
        FROM trades 
        WHERE status = 'CLOSED'
        GROUP BY side
    """)
    for r in cur.fetchall():
        side_wr = (r['wins'] / r['count'] * 100) if r['count'] else 0
        print(f"   - {r['side']:<5}: {r['count']:2d} trades | WR: {side_wr:5.1f}% | Net PnL: ${r['net_pnl']:+7.2f}")

    # 4. Performance Over Time (Chronological 10-trade chunks)
    print("\n4. CHRONOLOGICAL DECAY (Last 15 trades vs Earlier trades):")
    cur.execute("SELECT id, symbol, side, entry_time, exit_time, realized_pnl, leverage FROM trades WHERE status='CLOSED' ORDER BY id ASC")
    all_trades = [dict(r) for r in cur.fetchall()]
    chunk_size = 10
    for i in range(0, len(all_trades), chunk_size):
        chunk = all_trades[i:i+chunk_size]
        c_wins = sum(1 for t in chunk if t['realized_pnl'] > 0)
        c_pnl = sum(t['realized_pnl'] for t in chunk)
        print(f"   - Trades #{chunk[0]['id']:2d} - #{chunk[-1]['id']:2d}: {c_wins}/{len(chunk)} wins ({c_wins/len(chunk)*100:.0f}%) | Net PnL: ${c_pnl:+7.2f}")

    # 5. Last 5 Trades Deep Breakdown
    print("\n5. LAST 5 TRADES INDIVIDUAL AUDIT:")
    for t in all_trades[-5:]:
        print(f"   - Trade #{t['id']} {t['symbol']} {t['side']} {t['leverage']}x: Entry={t['entry_time']} -> Exit={t['exit_time']} | PnL=${t['realized_pnl']:+6.2f}")

    # 6. Holding Duration Analysis
    print("\n6. HOLDING DURATION VS PROFITABILITY:")
    cur.execute("""
        SELECT 
            CASE 
                WHEN (julianday(exit_time) - julianday(entry_time))*24 < 1.0 THEN '< 1 Hour'
                WHEN (julianday(exit_time) - julianday(entry_time))*24 < 4.0 THEN '1 - 4 Hours'
                WHEN (julianday(exit_time) - julianday(entry_time))*24 < 8.0 THEN '4 - 8 Hours'
                ELSE '> 8 Hours'
            END as duration_bucket,
            COUNT(*) as count,
            SUM(CASE WHEN realized_pnl > 0 THEN 1 ELSE 0 END) as wins,
            ROUND(SUM(realized_pnl), 2) as net_pnl
        FROM trades
        WHERE status = 'CLOSED' AND exit_time IS NOT NULL AND entry_time IS NOT NULL
        GROUP BY duration_bucket
        ORDER BY count DESC
    """)
    for r in cur.fetchall():
        print(f"   - {r['duration_bucket']:<12}: {r['count']:2d} trades | Wins: {r['wins']} | Net PnL: ${r['net_pnl']:+7.2f}")

    # 7. Agent Deliberations & Consensus Behavior
    print("\n7. AGENT DELIBERATIONS ANALYSIS:")
    cur.execute("SELECT COUNT(*) FROM agent_logs")
    total_logs = cur.fetchone()[0]
    cur.execute("SELECT proposed_action, count(*) FROM agent_logs GROUP BY proposed_action")
    print(f"   - Total Council Deliberations: {total_logs}")
    for r in cur.fetchall():
        print(f"     Action '{r[0]}': {r[1]} times")

if __name__ == '__main__':
    main()
