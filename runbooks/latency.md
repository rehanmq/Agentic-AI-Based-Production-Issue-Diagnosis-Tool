# Dependencies
## Pricing deadline
An upstream pricing timeout can produce a high p99 with HTTP 504 while database connections are available. Correlate request trace IDs with the pricing client deadline. Bucket estimates are approximate.
## Cascading retries
Repeated attempts can multiply traffic and exhaust the remaining request budget. Look for increasing request counts and tail latency ahead of pool pressure.
