import os
import hashlib
import hmac
import requests
import time
import threading
import json

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.layout import Layout
from rich.live import Live
from rich.text import Text
from rich import box
from rich.prompt import Prompt
from rich.rule import Rule
from rich.columns import Columns
from rich.align import Align

# -------------------------------------------------------
# CONFIGURATION - Replace with your actual credentials
# -------------------------------------------------------
BASE_URL = 'https://api.india.delta.exchange'
API_KEY = os.getenv("MY_TRADING_API_KEY")
API_SECRET = os.getenv("MY_TRADING_API_SECRET")
REFRESH_INTERVAL = 5  # seconds between refreshes

console = Console()

# -------------------------------------------------------
# GLOBAL STATE
# -------------------------------------------------------
alert_triggered = False
alert_type = None
alert_upnl = 0.0
state_lock = threading.Lock()

# -------------------------------------------------------
# BRANDING & STYLE CONSTANTS
# -------------------------------------------------------
HEADER_GRADIENT = "bold white on navy_blue"
POSITIVE_STYLE  = "bold bright_green"
NEGATIVE_STYLE  = "bold bright_red"
NEUTRAL_STYLE   = "bold bright_white"
DIM_STYLE       = "dim white"
ACCENT_BLUE     = "bright_blue"
ACCENT_CYAN     = "bright_cyan"
ACCENT_YELLOW   = "bright_yellow"
ACCENT_MAGENTA  = "magenta"

SPARK_CHARS = ["▁", "▂", "▃", "▄", "▅", "▆", "▇", "█"]

upnl_history = []   # rolling list of total_upnl values for sparkline
MAX_HISTORY   = 20


# -------------------------------------------------------
# STARTUP: Ask user for Target and SL
# -------------------------------------------------------
def get_user_targets():
    console.print()
    console.print(Rule("[bold bright_cyan]DELTA EXCHANGE  |  UPNL Position Monitor[/bold bright_cyan]", style="bright_blue"))
    console.print()
    console.print(Panel(
        Align.center(
            "[bold bright_cyan]Welcome to the Live Position Dashboard[/bold bright_cyan]\n\n"
            "[dim]Monitor your open positions in real-time with auto-close on target or stop-loss.[/dim]\n\n"
            "[bright_yellow]Enter your Target Profit and Stop Loss below (in USD).[/bright_yellow]"
        ),
        border_style="bright_blue",
        box=box.ROUNDED,
        padding=(1, 4),
    ))
    console.print()

    while True:
        try:
            target_input = Prompt.ask("[bold bright_green]  Target Profit (USD)[/bold bright_green]")
            target = float(target_input)
            if target <= 0:
                console.print("[red]  Must be a positive number. Try again.[/red]")
                continue
            break
        except ValueError:
            console.print("[red]  Invalid input. Enter a numeric value.[/red]")

    while True:
        try:
            sl_input = Prompt.ask("[bold bright_red]  Stop Loss    (USD, positive number)[/bold bright_red]")
            sl = float(sl_input)
            if sl <= 0:
                console.print("[red]  Must be a positive number. Try again.[/red]")
                continue
            break
        except ValueError:
            console.print("[red]  Invalid input. Enter a numeric value.[/red]")

    console.print()
    console.print(Panel(
        Align.center(
            f"[bright_green]Target Profit :[/bright_green]  [bold bright_green]+{target:.2f} USD[/bold bright_green]\n"
            f"[bright_red]Stop Loss     :[/bright_red]  [bold bright_red]-{sl:.2f} USD[/bold bright_red]\n\n"
            f"[dim]Dashboard starting in 1 second...[/dim]"
        ),
        title="[bold bright_yellow] Configuration Saved [/bold bright_yellow]",
        border_style="bright_yellow",
        box=box.ROUNDED,
        padding=(1, 4),
    ))
    console.print()
    time.sleep(1)
    return target, sl


# -------------------------------------------------------
# AUTHENTICATION
# -------------------------------------------------------
def generate_signature(secret, message):
    message = bytes(message, 'utf-8')
    secret  = bytes(secret,  'utf-8')
    h = hmac.new(secret, message, hashlib.sha256)
    return h.hexdigest()


def get_auth_headers(method, path, query_string='', payload=''):
    timestamp      = str(int(time.time()))
    signature_data = method + timestamp + path + query_string + payload
    signature      = generate_signature(API_SECRET, signature_data)
    return {
        'api-key':      API_KEY,
        'timestamp':    timestamp,
        'signature':    signature,
        'User-Agent':   'python-rich-dashboard',
        'Content-Type': 'application/json',
    }


# -------------------------------------------------------
# API CALLS
# -------------------------------------------------------
def get_all_positions():
    path    = '/v2/positions/margined'
    url     = f'{BASE_URL}{path}'
    headers = get_auth_headers('GET', path)
    try:
        resp = requests.get(url, headers=headers, timeout=(3, 27))
        data = resp.json()
        if data.get('success'):
            return data.get('result', []), None
        return [], str(data.get('error', 'Unknown error'))
    except Exception as e:
        return [], str(e)


def get_product_info(symbol):
    path = f'/v2/products/{symbol}'
    url  = f'{BASE_URL}{path}'
    try:
        resp = requests.get(url, timeout=(3, 27))
        data = resp.json()
        if data.get('success'):
            result = data.get('result', {})
            return {
                'contract_value':        float(result.get('contract_value', 1)),
                'contract_unit_currency': result.get('contract_unit_currency', ''),
                'settling_asset':        result.get('settling_asset', {}).get('symbol', 'USD'),
                'notional_type':         result.get('notional_type', 'vanilla'),
                'product_id':            result.get('id'),
            }
    except Exception:
        pass
    return {'contract_value': 1, 'contract_unit_currency': '', 'settling_asset': 'USD',
            'notional_type': 'vanilla', 'product_id': None}


def get_mark_prices(symbols):
    if not symbols:
        return {}
    symbols_str = ','.join(symbols)
    path = f'/v2/tickers/{symbols_str}'
    url  = f'{BASE_URL}{path}'
    try:
        resp = requests.get(url, timeout=(3, 27))
        data = resp.json()
        if data.get('success'):
            result = data.get('result', {})
            if isinstance(result, list):
                return {item['symbol']: item for item in result}
            elif isinstance(result, dict):
                return {result['symbol']: result}
    except Exception as e:
        console.log(f"[red]Ticker error: {e}[/red]")
    return {}


def get_wallet_balances():
    path    = '/v2/wallet/balances'
    url     = f'{BASE_URL}{path}'
    headers = get_auth_headers('GET', path)
    try:
        resp = requests.get(url, headers=headers, timeout=(3, 27))
        data = resp.json()
        if data.get('success'):
            return {w['asset_symbol']: w for w in data.get('result', [])}
    except Exception as e:
        console.log(f"[red]Wallet error: {e}[/red]")
    return {}


def close_all_positions():
    positions, err = get_all_positions()
    if err or not positions:
        return False, f"Could not fetch positions: {err}"

    results = []
    for pos in positions:
        size       = int(pos.get('size', 0))
        product_id = pos.get('product_id')
        symbol     = pos.get('product_symbol', '')

        if size == 0 or not product_id:
            continue

        close_side = 'sell' if size > 0 else 'buy'
        close_size = abs(size)

        path = '/v2/orders'
        url  = f'{BASE_URL}{path}'
        payload_dict = {
            "product_id": product_id,
            "size":       close_size,
            "side":       close_side,
            "order_type": "market_order",
            "reduce_only": "true",
        }
        payload = json.dumps(payload_dict)
        headers = get_auth_headers('POST', path, '', payload)

        try:
            resp = requests.post(url, data=payload, headers=headers, timeout=(3, 27))
            data = resp.json()
            if data.get('success'):
                results.append(f"[bright_green]  Closed {symbol} ({close_side.upper()} {close_size})[/bright_green]")
            else:
                results.append(f"[bright_red]  Failed {symbol}: {data.get('error', 'unknown')}[/bright_red]")
        except Exception as e:
            results.append(f"[bright_red]  Exception closing {symbol}: {e}[/bright_red]")

    return True, results


# -------------------------------------------------------
# UPNL CALCULATION
# -------------------------------------------------------
def calculate_upnl(position, mark_price, product_info):
    try:
        size           = int(position.get('size', 0))
        entry_price    = float(position.get('entry_price', 0))
        contract_value = product_info.get('contract_value', 1)
        if size == 0 or mark_price == 0:
            return 0.0
        return (mark_price - entry_price) * size * contract_value
    except (ValueError, TypeError):
        return 0.0


# -------------------------------------------------------
# RICH HELPERS
# -------------------------------------------------------
def fmt_pnl(value, suffix=''):
    t = Text()
    if value > 0:
        t.append(f"+{value:.2f}{suffix}", style=POSITIVE_STYLE)
    elif value < 0:
        t.append(f"{value:.2f}{suffix}", style=NEGATIVE_STYLE)
    else:
        t.append(f"{value:.2f}{suffix}", style=DIM_STYLE)
    return t


def fmt_side(size):
    t = Text()
    if size > 0:
        t.append("  LONG  ", style="bold bright_green on dark_green")
    else:
        t.append("  SHORT  ", style="bold bright_red on dark_red")
    return t


def fmt_price(value):
    return Text(f"{value:,.4f}", style="bright_white")


def make_sparkline(history):
    if not history:
        return Text("No data yet", style=DIM_STYLE)
    mn  = min(history)
    mx  = max(history)
    rng = mx - mn if mx != mn else 1
    t   = Text()
    for v in history:
        idx   = int((v - mn) / rng * (len(SPARK_CHARS) - 1))
        style = POSITIVE_STYLE if v >= 0 else NEGATIVE_STYLE
        t.append(SPARK_CHARS[idx], style=style)
    return t


def upnl_progress_bar(current_upnl, target, sl, bar_width=36):
    total_range = target + sl
    if total_range == 0:
        return Text("N/A")

    normalized = (current_upnl + sl) / total_range
    normalized = max(0.0, min(1.0, normalized))

    filled = int(normalized * bar_width)
    empty  = bar_width - filled
    pct    = normalized * 100

    bar = Text()
    bar.append(f" -{sl:.0f}$ ", style=NEGATIVE_STYLE)
    bar.append("┃", style="bright_white")
    bar.append("█" * filled, style=POSITIVE_STYLE if current_upnl >= 0 else NEGATIVE_STYLE)
    bar.append("░" * empty,  style="grey30")
    bar.append("┃", style="bright_white")
    bar.append(f" +{target:.0f}$ ", style=POSITIVE_STYLE)
    bar.append(f"[{pct:.1f}%]", style=ACCENT_YELLOW)
    return bar


def make_stat_card(title, value, border_color, value_style=None):
    v = Text(str(value), style=value_style) if value_style else value
    return Panel(
        Align.center(v, vertical="middle"),
        title=f"[dim]{title}[/dim]",
        border_style=border_color,
        box=box.ROUNDED,
        padding=(0, 1),
    )


# -------------------------------------------------------
# DASHBOARD BUILDER
# -------------------------------------------------------
def build_dashboard(positions, mark_prices, product_cache, wallet_balances,
                    last_updated, target, sl, error_msg=None):
    global alert_triggered, alert_type, alert_upnl, upnl_history

    # ── Compute UPNL ──────────────────────────────────────
    total_upnl    = 0.0
    total_realized = 0.0
    long_count    = 0
    short_count   = 0
    rows          = []

    for pos in positions:
        symbol      = pos.get('product_symbol', 'N/A')
        size        = int(pos.get('size', 0))
        entry_price = float(pos.get('entry_price', 0))
        realized_pnl = float(pos.get('realized_pnl', 0))
        liq_price   = pos.get('liquidation_price') or 'N/A'

        pinfo      = product_cache.get(symbol, {'contract_value': 1, 'settling_asset': 'USD'})
        ticker     = mark_prices.get(symbol, {})
        mark_price = float(ticker.get('mark_price') or 0)

        upnl        = calculate_upnl(pos, mark_price, pinfo)
        total_upnl += upnl
        total_realized += realized_pnl

        if size > 0:
            long_count += 1
        else:
            short_count += 1

        rows.append((symbol, size, entry_price, mark_price, upnl, realized_pnl, liq_price))

    # Rolling sparkline history
    upnl_history.append(total_upnl)
    if len(upnl_history) > MAX_HISTORY:
        upnl_history.pop(0)

    # ── Trigger check ─────────────────────────────────────
    with state_lock:
        if not alert_triggered:
            if total_upnl >= target:
                alert_triggered = True
                alert_type      = 'TARGET'
                alert_upnl      = total_upnl
            elif total_upnl <= -sl:
                alert_triggered = True
                alert_type      = 'STOP LOSS'
                alert_upnl      = total_upnl

    with state_lock:
        triggered = alert_triggered
        a_type    = alert_type

    # ── Wallet ────────────────────────────────────────────
    usd_wallet        = wallet_balances.get('USD', {})
    position_margin   = float(usd_wallet.get('position_margin',   0) or 0)
    blocked_margin    = float(usd_wallet.get('blocked_margin',    0) or 0)
    available_balance = float(usd_wallet.get('available_balance', 0) or 0)
    wallet_balance    = float(usd_wallet.get('balance',           0) or 0)

    # ── Layout ────────────────────────────────────────────
    layout = Layout()
    layout.split_column(
        Layout(name="header",   size=3),
        Layout(name="alert",    size=3),
        Layout(name="stats",    size=5),
        Layout(name="progress", size=4),
        Layout(name="table"),
        Layout(name="footer",   size=3),
    )

    # ── Header ────────────────────────────────────────────
    header_text = Text(justify="center")
    header_text.append("  DELTA EXCHANGE  ", style="bold bright_cyan")
    header_text.append("│", style="bright_blue")
    header_text.append("  Live Position Monitor  ", style="bold white")
    header_text.append("│", style="bright_blue")
    header_text.append("  UPNL Dashboard  ", style="bold bright_cyan")

    layout["header"].update(Panel(
        Align.center(header_text, vertical="middle"),
        style="on grey7",
        border_style="bright_blue",
        box=box.HEAVY,
    ))

    # ── Alert Banner ──────────────────────────────────────
    if triggered:
        if a_type == 'TARGET':
            alert_text = Text(justify="center")
            alert_text.append("  TARGET HIT  ", style="bold black on bright_green")
            alert_text.append("   Auto-closing all positions now...   ", style="bold bright_green")
            layout["alert"].update(Panel(
                Align.center(alert_text, vertical="middle"),
                border_style="bright_green",
                box=box.HEAVY,
                style="on dark_green",
            ))
        else:
            alert_text = Text(justify="center")
            alert_text.append("  STOP LOSS HIT  ", style="bold white on bright_red")
            alert_text.append("   Auto-closing all positions now...   ", style="bold bright_red")
            layout["alert"].update(Panel(
                Align.center(alert_text, vertical="middle"),
                border_style="bright_red",
                box=box.HEAVY,
                style="on dark_red",
            ))
    else:
        status_dot = "[bright_green]●[/bright_green]"
        layout["alert"].update(Panel(
            Align.center(
                Text.from_markup(
                    f"{status_dot}  Monitoring Active  {status_dot}   "
                    f"[dim]Target:[/dim] [bright_green]+{target:.2f} USD[/bright_green]   "
                    f"[dim]Stop Loss:[/dim] [bright_red]-{sl:.2f} USD[/bright_red]   "
                    f"[dim]Refresh:[/dim] [bright_cyan]{REFRESH_INTERVAL}s[/bright_cyan]"
                ),
                vertical="middle",
            ),
            border_style="bright_blue",
            box=box.ROUNDED,
            style="on grey7",
        ))

    # ── Stat Cards ────────────────────────────────────────
    upnl_text = fmt_pnl(total_upnl, ' USD')
    realized_text = fmt_pnl(total_realized, ' USD')
    spark = make_sparkline(upnl_history)

    stats_grid = Table.grid(expand=True, padding=(0, 1))
    for _ in range(8):
        stats_grid.add_column(justify="center", ratio=1)

    stats_grid.add_row(
        make_stat_card("Positions",        f"{len(positions)}",              "bright_cyan",    f"bold bright_cyan"),
        make_stat_card("Long",             f"{long_count}",                  "bright_green",   f"bold bright_green"),
        make_stat_card("Short",            f"{short_count}",                 "bright_red",     f"bold bright_red"),
        make_stat_card("Total UPNL",       upnl_text,                        "bright_yellow"),
        make_stat_card("Realized PnL",     realized_text,                    "cyan"),
        make_stat_card("Position Margin",  f"{position_margin:.2f} USD",     "magenta",        "magenta"),
        make_stat_card("Blocked Margin",   f"{blocked_margin:.2f} USD",      "bright_magenta", "bright_magenta"),
        make_stat_card("Available",        f"{available_balance:.2f} USD",   "bright_white",   "bold bright_white"),
    )
    layout["stats"].update(stats_grid)

    # ── Progress Bar ──────────────────────────────────────
    progress_bar = upnl_progress_bar(total_upnl, target, sl)
    spark_line   = make_sparkline(upnl_history)

    progress_inner = Table.grid(expand=True, padding=(0, 2))
    progress_inner.add_column(justify="center", ratio=3)
    progress_inner.add_column(justify="center", ratio=1)
    progress_inner.add_row(
        Panel(
            Align.center(progress_bar, vertical="middle"),
            title="[dim]UPNL Progress[/dim]",
            border_style="bright_yellow",
            box=box.ROUNDED,
        ),
        Panel(
            Align.center(spark_line, vertical="middle"),
            title="[dim]UPNL Trend (last 20)[/dim]",
            border_style=ACCENT_CYAN,
            box=box.ROUNDED,
        ),
    )
    layout["progress"].update(progress_inner)

    # ── Positions Table ───────────────────────────────────
    if error_msg:
        layout["table"].update(Panel(
            Align.center(Text(f"Error: {error_msg}", style="bold bright_red")),
            border_style="bright_red",
            box=box.ROUNDED,
        ))
    elif not positions:
        layout["table"].update(Panel(
            Align.center(Text("No open positions found.", style="bright_yellow")),
            title="[dim]Positions[/dim]",
            border_style="bright_yellow",
            box=box.ROUNDED,
        ))
    else:
        table = Table(
            box=box.SIMPLE_HEAVY,
            border_style="bright_blue",
            header_style="bold bright_cyan on grey15",
            show_lines=False,
            expand=True,
            show_edge=True,
            padding=(0, 1),
        )
        table.add_column("Symbol",       style="bold bright_cyan",  justify="left",   min_width=22)
        table.add_column("Side",                                     justify="center", min_width=9)
        table.add_column("Size",         style="bright_white",       justify="right",  min_width=8)
        table.add_column("Entry Price",  style="bright_white",       justify="right",  min_width=14)
        table.add_column("Mark Price",   style="bright_yellow",      justify="right",  min_width=14)
        table.add_column("UPNL (USD)",                               justify="right",  min_width=15)
        table.add_column("Realized PnL",                             justify="right",  min_width=15)
        table.add_column("Liq. Price",   style="bright_red",         justify="right",  min_width=14)

        for i, (symbol, size, entry_price, mark_price, upnl, realized_pnl, liq_price) in enumerate(rows):
            row_style = "on grey7" if i % 2 == 0 else ""
            table.add_row(
                symbol,
                fmt_side(size),
                str(abs(size)),
                f"{entry_price:,.4f}",
                f"{mark_price:,.4f}",
                fmt_pnl(upnl),
                fmt_pnl(realized_pnl),
                str(liq_price),
                style=row_style,
            )

        # Separator + totals row
        table.add_section()
        table.add_row(
            Text("TOTAL", style="bold bright_white"),
            "", "", "", "",
            fmt_pnl(total_upnl),
            fmt_pnl(total_realized),
            "",
            style="on grey15",
        )

        layout["table"].update(Panel(
            table,
            title="[bold bright_cyan] Open Positions [/bold bright_cyan]",
            border_style="bright_blue",
            box=box.ROUNDED,
        ))

    # ── Footer ────────────────────────────────────────────
    footer_text = Text(justify="center")
    footer_text.append("Last Updated: ", style=DIM_STYLE)
    footer_text.append(last_updated,     style="bright_cyan")
    footer_text.append("   │   ",        style=DIM_STYLE)
    footer_text.append("Wallet Balance: ", style=DIM_STYLE)
    footer_text.append(f"{wallet_balance:.2f} USD", style="bright_white")
    footer_text.append("   │   ",        style=DIM_STYLE)
    footer_text.append("Ctrl+C to exit", style=DIM_STYLE)

    layout["footer"].update(Panel(
        Align.center(footer_text, vertical="middle"),
        border_style="grey30",
        box=box.ROUNDED,
        style="on grey7",
    ))

    return layout


# -------------------------------------------------------
# AUTO CLOSE HANDLER
# -------------------------------------------------------
def handle_auto_close(live, a_type, a_upnl):
    live.stop()
    console.print()
    console.print(Rule(style="bright_blue"))

    if a_type == 'TARGET':
        console.print(Panel(
            Align.center(
                f"[bold bright_green]TARGET REACHED![/bold bright_green]\n\n"
                f"[dim]Total UPNL:[/dim]  [bold bright_green]+{a_upnl:.2f} USD[/bold bright_green]\n\n"
                f"[bold bright_yellow]Exiting all positions now... Please wait.[/bold bright_yellow]"
            ),
            title="[bold bright_green]  TARGET HIT - EXITING POSITIONS  [/bold bright_green]",
            border_style="bright_green",
            box=box.DOUBLE,
            padding=(1, 4),
        ))
    else:
        console.print(Panel(
            Align.center(
                f"[bold bright_red]STOP LOSS HIT![/bold bright_red]\n\n"
                f"[dim]Total UPNL:[/dim]  [bold bright_red]{a_upnl:.2f} USD[/bold bright_red]\n\n"
                f"[bold bright_yellow]Exiting all positions now... Please wait.[/bold bright_yellow]"
            ),
            title="[bold bright_red]  STOP LOSS HIT - EXITING POSITIONS  [/bold bright_red]",
            border_style="bright_red",
            box=box.DOUBLE,
            padding=(1, 4),
        ))

    console.print()
    console.print(Rule("[dim]Submitting Close Orders[/dim]", style="bright_yellow"))
    console.print()

    success, results = close_all_positions()

    if isinstance(results, list):
        for r in results:
            console.print(f"  {r}")
    else:
        console.print(f"  [bright_red]{results}[/bright_red]")

    console.print()
    console.print(Rule(style="bright_blue"))
    console.print()
    console.print(Panel(
        Align.center(
            "[bold bright_green]All positions have been closed successfully.[/bold bright_green]\n\n"
            "[dim]Dashboard is now exiting. Have a great day![/dim]"
        ),
        title="[bold bright_green]  DONE  [/bold bright_green]",
        border_style="bright_green",
        box=box.DOUBLE,
        padding=(1, 4),
    ))
    console.print()


# -------------------------------------------------------
# MAIN LOOP
# -------------------------------------------------------
def main():
    global alert_triggered, alert_type, alert_upnl

    target, sl = get_user_targets()

    product_cache = {}

    with Live(console=console, refresh_per_second=2, screen=True) as live:
        while True:
            try:
                with state_lock:
                    triggered = alert_triggered
                    a_type    = alert_type
                    a_upnl    = alert_upnl

                if triggered:
                    handle_auto_close(live, a_type, a_upnl)
                    break

                last_updated = time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())

                positions, error_msg = get_all_positions()

                for pos in positions:
                    sym = pos.get('product_symbol')
                    if sym and sym not in product_cache:
                        product_cache[sym] = get_product_info(sym)

                symbols = list({pos['product_symbol'] for pos in positions if pos.get('product_symbol')})
                mark_prices = {}
                for i in range(0, len(symbols), 10):
                    mark_prices.update(get_mark_prices(symbols[i:i + 10]))

                wallet_balances = get_wallet_balances()

                dashboard = build_dashboard(
                    positions, mark_prices, product_cache,
                    wallet_balances, last_updated, target, sl, error_msg
                )
                live.update(dashboard)

            except KeyboardInterrupt:
                break
            except Exception as e:
                try:
                    live.update(Panel(
                        Align.center(Text(f"Error: {e}", style="bold bright_red")),
                        border_style="bright_red",
                        box=box.ROUNDED,
                    ))
                except Exception:
                    pass

            time.sleep(REFRESH_INTERVAL)

    console.print()
    console.print(Rule(style="bright_blue"))
    console.print(Align.center(Text("\nDashboard stopped. Goodbye!\n", style="bold bright_cyan")))
    console.print(Rule(style="bright_blue"))
    console.print()


if __name__ == '__main__':
    main()
