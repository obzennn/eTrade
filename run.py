import os
import sys
import subprocess
import time
import shutil
import json
import urllib.request
import webbrowser
import argparse
from pathlib import Path
import uvicorn

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT_DIR / "src" / "frontend"
DATA_DIR = ROOT_DIR / "data"
FRONTEND_LOG = DATA_DIR / "frontend.log"


def print_banner():
    banner = """
======================================================================
  ______               __     ______            _            
 /_  __/________ _____/ /__  / ____/____  ____ _(_)____  ___ 
  / / / ___/ __ `/ __  / _ \/ __/  / __ \/ __ `/ // __ \/ _ \\
 / / / /  / /_/ / /_/ /  __/ /___ / / / / /_/ / // / / /  __/
/_/ /_/   \__,_/\__,_/\___/_____//_/ /_/\__, /_//_/ /_/\___/ 
                                       /____/                
  Autonomous AI Crypto Trading Engine
  5-Agent Trading Council • Smart Money Concepts & Institutional Risk
======================================================================
"""
    print(banner)


def check_ai_engine():
    print("[2/3] Checking AI Engine (Groq Cloud LPU)...")
    env_file = ROOT_DIR / ".env"
    groq_key = ""
    groq_model = "openai/gpt-oss-120b"

    if env_file.exists():
        try:
            with open(env_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("GROQ_API_KEY="):
                        groq_key = line.split("=", 1)[1].strip()
                    elif line.startswith("GROQ_MODEL="):
                        groq_model = line.split("=", 1)[1].strip()
        except Exception:
            pass

    if groq_key:
        print(f"      [OK] Groq Cloud LPU Active (Model: {groq_model})")
        print("           Ultra-fast sub-400ms cloud inference enabled.")
        return True
    else:
        print("      [WARN] GROQ_API_KEY not configured in .env.")
        print("             Deterministic algorithmic fallback engine will be used.")
        return False


def check_env():
    print("[2/3] Checking Environment Configuration...")
    env_file = ROOT_DIR / ".env"
    example_file = ROOT_DIR / ".env.example"
    if not env_file.exists():
        if example_file.exists():
            shutil.copy(example_file, env_file)
            print("      [OK] Created .env from .env.example (Default: TESTNET mode).")
        else:
            print("      [WARN] Neither .env nor .env.example found.")
    else:
        print("      [OK] .env configuration loaded.")


def check_frontend_deps():
    print("[3/3] Checking Frontend Dependencies...")
    node_modules = FRONTEND_DIR / "node_modules"
    if not node_modules.exists():
        print("      Installing frontend npm packages (first-time setup, please wait)...")
        npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
        try:
            subprocess.run([npm_cmd, "install"], cwd=str(FRONTEND_DIR), check=True)
            print("      [OK] Frontend dependencies installed successfully.")
        except Exception as e:
            print(f"      [WARN] npm install encountered an issue: {e}")
    else:
        print("      [OK] Frontend node_modules ready.")


def is_port_open(port: int) -> bool:
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}", headers={"User-Agent": "TradeEngine"})
        with urllib.request.urlopen(req, timeout=1) as resp:
            return resp.status == 200
    except Exception:
        return False


def get_listening_pids(port: int):
    """Finds PIDs listening on a specific TCP port on Windows."""
    pids = set()
    try:
        out = subprocess.check_output(f"netstat -ano -p tcp | findstr :{port}", shell=True).decode()
        for line in out.strip().splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[3] == "LISTENING":
                pids.add(int(parts[4]))
    except Exception:
        pass
    return list(pids)


def kill_pid(pid: int):
    """Terminates process tree by PID on Windows."""
    try:
        subprocess.run(["taskkill", "/F", "/PID", str(pid), "/T"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    except Exception:
        pass


def stop_all():
    """Stops all running TradeEngine backend and frontend processes."""
    print("======================================================================")
    print("  Stopping TradeEngine Autonomous System...")
    print("======================================================================")
    stopped_count = 0

    # Kill any processes on port 5000 (backend)
    for p in get_listening_pids(5000):
        kill_pid(p)
        stopped_count += 1

    # Kill any processes on port 3000 (frontend)
    for p in get_listening_pids(3000):
        kill_pid(p)
        stopped_count += 1

    time.sleep(1)
    print(f"[OK] TradeEngine services stopped successfully (closed {stopped_count} processes).")
    print("     Ports 5000 and 3000 are now released.")


def show_status():
    """Displays real-time status of backend, frontend, AI Council, and active positions."""
    print_banner()
    backend_up = False
    try:
        req = urllib.request.Request("http://127.0.0.1:5000/health", headers={"User-Agent": "TradeEngine"})
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            backend_up = (resp.status == 200)
    except Exception:
        pass

    frontend_pids = get_listening_pids(3000)

    print("STATUS SUMMARY:")
    print(f" - Backend Engine (Port 5000) : {'[ONLINE]' if backend_up else '[OFFLINE]'}")
    print(f" - Frontend UI    (Port 3000) : {'[ONLINE]' if frontend_pids else '[OFFLINE]'}")

    if backend_up:
        try:
            req = urllib.request.Request("http://127.0.0.1:5000/api/v1/status")
            with urllib.request.urlopen(req, timeout=2) as resp:
                data = json.loads(resp.read().decode())
                print(f" - Trading Mode               : {data.get('trading_mode', 'N/A').upper()}")
                print(f" - Active Symbol              : {data.get('active_symbol', 'N/A')}")
                print(f" - Total Equity               : ${data.get('total_equity', 0.0):,.2f}")
                print(f" - Daily PnL                  : ${data.get('daily_pnl', 0.0):,.2f}")
                print(f" - Active Session             : {data.get('session', {}).get('active_session', 'N/A')}")
                print(f" - Uptime                     : {round(data.get('uptime_seconds', 0)/3600, 1)} hours")
        except Exception:
            pass

        try:
            req_pos = urllib.request.Request("http://127.0.0.1:5000/api/v1/positions")
            with urllib.request.urlopen(req_pos, timeout=2) as resp:
                positions = json.loads(resp.read().decode())
                print(f" - Open Positions             : {len(positions)}")
                for p in positions:
                    print(f"    * {p.get('side')} {p.get('symbol')} {p.get('size')} @ ${p.get('entry_price')} (uPnL: ${p.get('unrealized_pnl', 0):+.2f})")
        except Exception:
            pass
    print("======================================================================\n")


def run_single_terminal():
    """
    Main Launcher: Runs in a SINGLE terminal!
    1. Starts Next.js frontend dev server as a background subprocess.
    2. Opens browser at http://localhost:3000.
    3. Runs Backend Trading Engine directly in this terminal window.
    4. Closing the browser tab/window has ZERO effect on the bot.
    5. Pressing Ctrl+C in this terminal stops everything gracefully.
    """
    print_banner()
    check_env()
    check_ai_engine()
    check_frontend_deps()

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Start Frontend in background (redirecting compile logs to data/frontend.log)
    print("\n[*] Starting Frontend Web Dashboard (Next.js 15 :3000)...")
    npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
    frontend_log_handle = open(FRONTEND_LOG, "w", encoding="utf-8")

    frontend_proc = subprocess.Popen(
        [npm_cmd, "run", "dev"],
        cwd=str(FRONTEND_DIR),
        stdout=frontend_log_handle,
        stderr=frontend_log_handle
    )

    # Wait for Next.js to be ready
    print("    Waiting for dashboard server to initialize...")
    for _ in range(15):
        time.sleep(1)
        if is_port_open(3000):
            print("    [OK] Frontend Dashboard is ready at http://localhost:3000")
            break

    # 2. Open browser
    try:
        webbrowser.open("http://localhost:3000")
    except Exception:
        pass

    # 3. Print reassuring banner & instructions in this single terminal
    print("\n" + "=" * 70)
    print("  [OK] TradeEngine is now RUNNING in this Single Terminal!")
    print("  -> Web Dashboard : http://localhost:3000 (Opened in browser)")
    print("  -> Backend Engine: http://127.0.0.1:5000")
    print("  -> API Docs      : http://127.0.0.1:5000/docs")
    print("  ------------------------------------------------------------------")
    print("  [INFO] CATATAN PENTING:")
    print("     Anda BEBAS MENUTUP BROWSER kapan saja!")
    print("     Bot di terminal ini akan TETAP BERJALAN 24/7 memantau pasar.")
    print("     Buka kembali http://localhost:3000 kapan pun Anda ingin melihat UI.")
    print("     Untuk menghentikan bot & frontend: Tekan Ctrl+C di terminal ini.")
    print("=" * 70 + "\n")

    # 4. Run Backend in foreground directly in this terminal
    from src.backend.config.settings import Config
    config = Config()

    try:
        uvicorn.run(
            "src.backend.main:app",
            host=config.DASHBOARD_HOST,
            port=config.DASHBOARD_PORT,
            log_level="info",
            reload=False
        )
    except KeyboardInterrupt:
        print("\n\n[!] Shutdown signal received. Stopping TradeEngine...")
    finally:
        print("[*] Terminating frontend dashboard server...")
        if frontend_proc.poll() is None:
            if sys.platform == "win32":
                kill_pid(frontend_proc.pid)
            frontend_proc.terminate()
            try:
                frontend_proc.wait(timeout=2)
            except Exception:
                frontend_proc.kill()

        # Clean up any leftover listeners on port 3000 to prevent orphaned node processes
        if sys.platform == "win32":
            for p in get_listening_pids(3000):
                kill_pid(p)

        frontend_log_handle.close()
        print("[OK] All TradeEngine services stopped gracefully. Goodbye!")


def main():
    parser = argparse.ArgumentParser(description="TradeEngine Autonomous AI Launcher")
    parser.add_argument("--stop", "-s", action="store_true", help="Gracefully stop any background TradeEngine processes")
    parser.add_argument("--status", action="store_true", help="Check status of TradeEngine services and open positions")

    args = parser.parse_args()

    if args.stop:
        stop_all()
        return

    if args.status:
        show_status()
        return

    run_single_terminal()


if __name__ == "__main__":
    main()

