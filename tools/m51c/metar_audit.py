"""Every stored METAR response, read again with version 2. Only reads.

TENERIFE_DATABASE_URL=... python tools/m51c/metar_audit.py
"""

import os
from collections import Counter

from tenerife.domain.model import QuarantinedRow
from tenerife.messaging.contract import expected, source_row
from tenerife.providers import metar
from tenerife.storage.ledger import connect

found: Counter[str] = Counter()
reports = set()
with connect(os.environ["TENERIFE_DATABASE_URL"]) as c:
    for receipt, at, body in c.execute(
        "SELECT receipt_id, received_at, body FROM ledger.receipt JOIN ledger.raw_body b"
        " ON b.sha256 = body_sha256 WHERE provider = 'metar' AND http_status = 200"
    ):
        found["responses"] += 1
        first, second = (expected(a, {}, body, receipt, at) for a in (metar.V1, metar.V2))
        found["rows"] += len(second)
        found["other rows than version 1"] += len(second) != len(first)
        for message in second:
            row = source_row(metar.V2, message)
            reports.add(
                message["event_id"] and message["observation_date"],
            )
            if isinstance(row, QuarantinedRow):
                found[row.code] += 1
                print(row)
            elif row != source_row(metar.V1, message):
                found["read differently"] += 1
print(dict(found), "times:", len(reports))
