"""Durable, conservative AI spending guard shared across server restarts.

An unanswered/cancelled request keeps its full reservation: lack of usage is not
evidence that a provider did not bill it. This is an app estimate, not a provider
billing limit. Configure a provider-side limit as an additional safeguard.
"""
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
from .ai import AnalysisError


class Budget:
    RESERVATION = 200_000  # $0.20, in millionths of a dollar, per API request.

    def __init__(self, store):
        self.store = store
        self.limit = int(Decimal(os.environ.get('ORGANIZER_AI_MONTHLY_BUDGET_USD', '0')) * 1_000_000)
        with store.connect() as c:
            c.execute('CREATE TABLE IF NOT EXISTS ai_spend (id TEXT PRIMARY KEY, month TEXT NOT NULL, amount INTEGER NOT NULL, settled INTEGER NOT NULL)')

    def reserve(self, provider, model):
        if self.limit <= 0:
            return None
        if provider != 'openai' or model != 'gpt-6-luna':
            raise AnalysisError('This public service only enables its budgeted OpenAI model.')
        month = datetime.now(timezone.utc).strftime('%Y-%m')
        rid = uuid.uuid4().hex
        with self.store.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            spent = c.execute('SELECT COALESCE(SUM(amount),0) FROM ai_spend WHERE month=?', (month,)).fetchone()[0]
            if spent + self.RESERVATION > self.limit:
                raise AnalysisError('This month’s AI allowance has been reached. Your assignment is saved; please try again next month.')
            c.execute('INSERT INTO ai_spend VALUES (?,?,?,0)', (rid,month,self.RESERVATION))
        return rid

    def settle(self, rid, usage):
        if not rid or not usage or 'input_tokens' not in usage or 'output_tokens' not in usage:
            return
        # Charge all input at the higher cache-write rate; no optimistic cache discounts.
        amount = int((Decimal(usage['input_tokens']) * Decimal('0.125') + Decimal(usage['output_tokens']) * Decimal('0.50')).to_integral_value(rounding=ROUND_CEILING))
        if amount < 0:
            return
        with self.store.connect() as c:
            c.execute('UPDATE ai_spend SET amount=?,settled=1 WHERE id=? AND settled=0', (amount,rid))
