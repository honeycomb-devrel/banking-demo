"""Simulated Android Concierge conversations: an agent client plus a backend split into services.

Shape comes from the real app in Honeycomb env trading-system-app (see README.md). One user message is
one trace, conversations tie traces together with gen_ai.conversation.id:

  concierge-android          POST                                 CLIENT root (also AppStart, app log events)
  concierge-api                POST /chat                         SERVER  (+ auth.verify_token, session.load, request.validate)
  concierge-orchestrator         invoke_agent Concierge           chat spans, execute_tool ask_<x>_specialist
  <x>-specialist                   invoke_agent <X>Specialist     same start/end as the ask_ tool span; chat + execute_tool
  <x>-service                        <METHOD> <route>             SERVER (tool backend); CLIENT call is in the specialist
                                       SELECT/UPDATE <table>      DB span
  concierge-evals            gen_ai.evaluation.result log records, a few seconds after the invoke_agent they score

and, behind the three confirm tools (apply_trade_change, apply_transfer, apply_rebalance), a back office in traces of their own (backoffice.py,
processes.py): the tool puts a message on a queue and the customer gets a ticket; workers, nightly runs and the app's status requests follow.
A customer can also ask the Concierge where the ticket stands: ticket-specialist's check_ticket tool reads the state the back office had (issue #43).

Everything is built in memory first and checked by validate.validate() (rules R1-R15, see OBJECTIVES.md O3 and O12).
Nothing is sent without --env-name and no --dry-run.

Usage (from the repo root):
  python3 -m concierge --start 2026-10-18T14:00Z --hours 6 --dry-run
  python3 -m concierge --start ... --hours 6 --env-name <env>        # sends to SIM_HONEYCOMB_API_KEY's env
"""
