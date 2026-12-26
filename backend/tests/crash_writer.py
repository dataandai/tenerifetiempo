"""Child process for the crash tests: write, say where it stands, then hang."""

import sys
import time

from db_support import KEY, batch, raw

from tenerife.storage.ledger import connect, record

url, point = sys.argv[1:]
connection = connect(url)
if point == "before_commit":
    with connection.transaction():
        record(connection, KEY, batch(raw("crash", 20, "22.80")))
        print("READY", flush=True)
        time.sleep(60)
else:
    record(connection, KEY, batch(raw("crash", 20, "22.80")))
    print("READY", flush=True)
    time.sleep(60)
