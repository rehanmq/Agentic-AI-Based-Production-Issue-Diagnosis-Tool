# Checkout database
## Pool pressure and lock waits
A busy connection pool plus HTTP 503 and pool acquisition timeout usually means requests cannot borrow a connection. Compare active transactions, waiting sessions and blocker PIDs. Distinguish a long row lock from a slow connection handshake. An idle connection alone is normal.
## Query regressions
Statement mean time is cumulative. Compare against current lock samples before attributing a slowdown to a query plan. Inspect rows touched and the age of the oldest transaction.
