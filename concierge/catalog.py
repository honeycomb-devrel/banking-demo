"""Constants and static data: the model, the services, the tools, device and name pools, conversation flows."""


PROVIDER, MODEL = "anthropic", "claude-haiku-4-5-20251001"
BACKEND_VERSION = "0.1.0-demo"
TOOL_LIMIT_MS = 8000
# The app reads a streamed answer, so its OkHttp read timeout is the longest gap between chunks, not a deadline for the whole answer. It is longer than
# the slowest inference (about 50 s). A user who gives up cancels the call at a random time in ABANDON_MS, always before the timeout.
APP_TIMEOUT_MS, ABANDON_MS = 5 * 60_000, (60_000, 240_000)
# A tool call that times out is cancelled at TOOL_LIMIT_MS, but its database query has no statement timeout and runs on for this many seconds
# (min, max). Only that DB span outlives its parent; schedule() leaves room for it before the window end.
DB_OUTLIVE_S = (120, 300)
# Runaway valuation scenario. 200,000 tokens is the context window of the model. One single-asset valuation result is 2,200-4,600 tokens
# (200-420 days of closes), so even the smallest portfolio (100 assets, at least 220,000 tokens of results) is over the window: the specialist
# overflows it after 44-90 assets, 6-11 model calls of 10 tool calls each. Every call sends the whole history again, so the tokens summed over
# the conversation are 0.5-1.2 million. The history is recorded on the span only as far as MAX_RECORDED_CHARS: the oldest messages are replaced by
# a note that says how many were left out (the real Strands instrumentation does the same); the token counts are those of the whole history.
CONTEXT_LIMIT_TOKENS = 200_000
MAX_RECORDED_CHARS = 30_000
MAX_ATTR_CHARS = 60_000  # Honeycomb rejects an event with a string field over 64 KB; the generator stops before it gets there
OVERFLOW_ERROR = "ContextWindowExceededError"
RUNAWAY_BATCH = 10  # tool calls the model asks for in one request (after the one call that lists the assets)
AGENT_BUG_OUTCOME, AGENT_BUG_TOOL = "agent_bug", "get_portfolio_breakdown"  # a bug in PortfolioSpecialist's own code, after this tool returned
# (error type, message, stack) of the unhandled exception in the code that totals the positions; the app is Node.js (TypeScript)
_SDK = ["    at EventLoop.runCycle (/app/node_modules/@strands-agents/sdk/dist/src/agent/event-loop.js:212:19)",
        "    at async Agent.invoke (/app/node_modules/@strands-agents/sdk/dist/src/agent/agent.js:143:9)"]
AGENT_BUGS = [("TypeError", "Cannot read properties of undefined (reading 'marketValue')",
               ["    at positionValue (/app/src/agents/portfolio/totals.ts:58:27)", "    at Array.reduce (<anonymous>)",
                "    at totalPositions (/app/src/agents/portfolio/totals.ts:41:22)", "    at summarizeBreakdown (/app/src/agents/portfolio/summary.ts:19:30)"] + _SDK),
              ("TypeError", "Cannot read properties of null (reading 'toFixed')",
               ["    at formatClass (/app/src/agents/portfolio/summary.ts:33:41)", "    at Array.map (<anonymous>)",
                "    at summarizeBreakdown (/app/src/agents/portfolio/summary.ts:27:24)"] + _SDK),
              ("RangeError", "toFixed() digits argument must be between 0 and 100",
               ["    at Number.toFixed (<anonymous>)", "    at weightOf (/app/src/agents/portfolio/totals.ts:72:35)",
                "    at totalPositions (/app/src/agents/portfolio/totals.ts:46:18)", "    at summarizeBreakdown (/app/src/agents/portfolio/summary.ts:19:30)"] + _SDK)]
AGENT_BUG_SPEC_ANSWER = ("I couldn't total your positions. An unexpected error ({type}: {message}) happened in my own code after the portfolio data came back, "
                         "so I have no figures to give you.")
AGENT_BUG_ANSWER = ("Sorry, {first}, my portfolio specialist hit an internal error while adding up your positions, so I can't show your portfolio right now. "
                    "Nothing is wrong with your account. Please try again later.")
RUNAWAY_FLOW, RUNAWAY_OUTCOME = "valuation", "context_overflow"  # a scenario of its own: not in START_FLOWS or OUTCOMES, so only beats start it

FIRST = ["Dana", "Marcus", "Priya", "Jordan", "Elena", "Tomás", "Aisha", "Wei", "Chloe", "Omar", "Ingrid", "Sam",
         "Noor", "Luca", "Hannah", "Diego", "Mei", "Rafael", "Grace", "Yusuf", "Freya", "Andre", "Keiko", "Nadia"]
LAST = ["Ruiz", "Okafor", "Shah", "Lindqvist", "Moreau", "Park", "Hassan", "Brennan", "Castillo", "Novak", "Adeyemi",
        "Tanaka", "Kowalski", "Reyes", "Bergström", "Mitchell", "Varga", "Sinclair", "Haddad", "Whitaker"]
SYMBOLS = ["FXA-EQ", "NVD-EQ", "ACM-EQ", "BNDX", "TLT-BD", "VNQ-RE", "GLD-CM", "ORB-EQ", "SPY-IX", "AGG-BD"]
# manufacturer, model name, identifier, os version, api level, build id, emulator
DEVICES = [("Google", "sdk_gphone64_arm64", "sdk_gphone64_arm64", "16", "36", "BE4B.251210.005", True),
           ("Google", "sdk_gphone16k_arm64", "sdk_gphone16k_arm64", "17", "37", "CP41.260831.007", True),
           ("Google", "Pixel 9", "tokay", "16", "36", "BP4A.251205.006", False),
           ("Google", "Pixel 8a", "akita", "16", "36", "BP4A.251205.006", False),
           ("samsung", "Galaxy S25", "SM-S931U", "16", "36", "BP2A.250605.031.A3", False),
           ("Google", "Pixel 10", "frankel", "17", "37", "CP41.260831.007", False)]
CARRIERS = [("T-Mobile", "310", "260"), ("Verizon", "311", "480"), ("AT&T", "310", "410")]
# version, release day (UTC); a customer adopts a release a few days later
RELEASES = [("0.0.9-demo", "2000-01-01"), ("0.1.0-demo", "2026-09-29"), ("0.1.1-demo", "2026-10-08"), ("0.2.0-demo", "2026-10-14")]

# The three confirm tools hand their work to a queue and return a ticket at once (issue #35, backoffice.py). Every other tool is a plain call.
QUEUE_TOOLS = {"apply_trade_change": "orders", "apply_transfer": "transfers.outbound", "apply_rebalance": "orders"}

AGENTS = {"portfolio": ("PortfolioSpecialist", "portfolio-specialist", "ask_portfolio_specialist"),
          "trades": ("TradesSpecialist", "trades-specialist", "ask_trades_specialist"),
          "transfers": ("TransfersSpecialist", "transfers-specialist", "ask_transfers_specialist"),
          "rebalance": ("RebalanceSpecialist", "rebalance-specialist", "ask_rebalance_specialist"),
          "ticket": ("TicketSpecialist", "ticket-specialist", "ask_ticket_specialist")}
# tool -> backend service, method, route, db operation, table, statement, median ms
TOOLS = {
    "get_portfolio_breakdown": ("portfolio-service", "GET", "/v1/portfolio/breakdown", "SELECT", "holdings",
                                "SELECT asset_class, SUM(quantity * price)::float8 AS value FROM holdings GROUP BY asset_class ORDER BY value DESC", 40),
    "list_assets": ("portfolio-service", "GET", "/v1/accounts/{account_id}/assets", "SELECT", "holdings",
                    "SELECT id, symbol, name FROM holdings WHERE account_id = $1 ORDER BY symbol", 90),
    "get_asset_valuation": ("portfolio-service", "GET", "/v1/accounts/{account_id}/assets/{asset_id}/valuation", "SELECT", "price_history",
                            "SELECT trade_date, close FROM price_history WHERE account_id = $1 AND asset_id = $2 ORDER BY trade_date DESC LIMIT 10", 110),
    "propose_rebalance": ("portfolio-service", "POST", "/v1/rebalance/proposals", "SELECT", "holdings",
                          "SELECT asset_class, symbol, quantity, price FROM holdings", 300),
    "apply_rebalance": ("portfolio-service", "POST", "/v1/rebalance/proposals/{id}/apply", "UPDATE", "holdings",
                        "UPDATE holdings SET quantity = $1 WHERE symbol = $2", 150),
    "list_pending_trades": ("trades-service", "GET", "/v1/trades", "SELECT", "pending_trades",
                            "SELECT id, side, symbol, quantity FROM pending_trades WHERE status = 'pending' ORDER BY id", 25),
    "propose_trade_change": ("trades-service", "POST", "/v1/trades/{id}/changes", "SELECT", "pending_trades",
                             "SELECT id, side, symbol, quantity FROM pending_trades WHERE id = $1", 6),
    "apply_trade_change": ("trades-service", "POST", "/v1/trades/{id}/changes/apply", "UPDATE", "pending_trades",
                           "UPDATE pending_trades SET quantity = $1 WHERE id = $2", 14),
    "propose_transfer": ("transfers-service", "POST", "/v1/transfers/proposals", "SELECT", "account",
                         "SELECT balance FROM account WHERE id = $1", 8),
    "apply_transfer": ("transfers-service", "POST", "/v1/transfers", "UPDATE", "account",
                       "UPDATE account SET balance = balance + $1 WHERE id = $2", 60),
    # reads a ticket the confirm tools handed out (issue #43); it never puts anything on a queue
    "check_ticket": ("ticket-status-service", "GET", "/v1/tickets/{ticket_id}", "SELECT", "tickets",
                     "SELECT state, attempt, updated_at FROM tickets WHERE id = $1", 12),
}
SYSTEM = {"PortfolioSpecialist": "You retrieve and summarize a verified customer's holdings and valuations using the provided tools only. Never estimate or "
                                 "invent a value you have not retrieved. list_assets returns the asset ids of an account; get_asset_valuation values one asset at a time.",
          "TradesSpecialist": "You list, propose changes to and apply changes to a customer's pending trades using the provided tools only. Never apply a change the customer has not confirmed.",
          "TransfersSpecialist": "You prepare and submit deposits and withdrawals using the provided tools only. Propose first, and submit only after the customer confirms the amount.",
          "TicketSpecialist": "You tell a customer where a ticket stands, using the check_ticket tool only. A ticket is the receipt for a trade, a transfer or a rebalance that was handed to the back office. "
                              "Report exactly the state the tool returns (queued, processing, retrying, completed, failed or dead_lettered), with the place in the queue and the reason when it gives them. Never guess.",
          "RebalanceSpecialist": "You guide a customer through a rebalance: ask for risk level, time horizon and any asset class to leave alone, then propose and apply a plan with the provided tools.",
          "Concierge": "You are the Concierge for Fakeco Securities, a pretend broker used for a demo. Be warm, brief, and clear. "
                       "All data is fake. For portfolio questions, ask the portfolio specialist. For pending trades, ask the trades "
                       "specialist. For adding or withdrawing cash, ask the transfers specialist. To rebalance the portfolio, hand off "
                       "to the rebalance specialist, and send it every chip answer and the confirmation too. When a customer asks where a ticket, "
                       "a trade, a transfer or a rebalance stands, ask the ticket specialist, and give it the ticket id from the conversation."}


START_FLOWS = {"portfolio": .28, "trades": .18, "transfer": .14, "transfer_direct": .08, "rebalance": .10, "general": .22}
FLOWS = {"portfolio": ["portfolio"], "trades": ["trades_list", "trades_change", "trades_confirm"],
         "transfer": ["transfer_form", "transfer_amount", "transfer_confirm"],
         "transfer_direct": ["transfer_amount", "transfer_confirm"],
         "rebalance": ["rb_start", "rb_risk", "rb_horizon", "rb_leave", "rb_confirm"], "general": ["general"],
         RUNAWAY_FLOW: ["valuation"]}
CHIPS = ("Show my portfolio", "Show my pending trades", "Transfer money", "Rebalance my portfolio", "Risk level:", "Time horizon:",
         "Leave alone:", "Leave nothing out")
STEP_INTENT = {"portfolio": "portfolio", "trades_list": "pending trades", "trades_change": "change trade",
               "trades_confirm": "confirm trade", "transfer_form": "transfer form", "transfer_amount": "transfer amount",
               "transfer_confirm": "confirm transfer", "rb_start": "rebalance", "rb_risk": "rebalance: risk",
               "rb_horizon": "rebalance: horizon", "rb_leave": "rebalance: leave", "rb_confirm": "rebalance: confirm",
               "general": "free question", "valuation": "asset valuations", "check_ticket": "ticket status"}
OUTCOMES = [("ok", .86), ("slow_but_ok", .06), ("provider_429_retry", .03), ("tool_timeout_recovered", .04), ("abandoned", .01)]
GENERAL_Q = [("What is my dividend income this year?", "I can't see dividend history in this chat yet. Your brokerage statement lists dividends by month, and I can show your holdings if that helps."),
             ("How do index funds work?", "An index fund holds the same stocks as a market index, so you own a small slice of the whole market at a low fee. It rarely beats the market, but it rarely lags by much either."),
             ("What's the difference between a Roth and a traditional IRA?", "A traditional IRA may give you a tax deduction now and taxes you on withdrawal. A Roth takes after-tax money now and withdrawals in retirement are generally tax free."),
             ("Is now a good time to buy bonds?", "I can't time the market, and this is a demo with fake data. Bonds add stability and income, and I can show how much of your portfolio they are today."),
             ("what does rebalancing even mean", "Rebalancing means moving money between asset classes so your mix matches the targets you want, for example selling some stocks after a rally to buy bonds."),
             ("How much cash should I keep on hand?", "Many people keep three to six months of expenses outside their investments. Your own number depends on your income and plans.")]

