# PMBook protocol v1

The interface between the C++ feed engine (separate project) and this market maker.
Both projects must implement it exactly.

**Transport:** newline-delimited JSON, one message per line, on stdout (default) or TCP `127.0.0.1:9100` (`--publish tcp`).

**Messages**

```json
{"v":1,"type":"book","asset_id":"...","seq":42,"ts_exchange_ms":0,"ts_recv_ns":0,"ts_pub_ns":0,"tick":0.01,"bids":[[0.68,120.0]],"asks":[[0.72,80.0]]}
{"v":1,"type":"trade","asset_id":"...","seq":43,"ts_exchange_ms":0,"ts_recv_ns":0,"price":0.72,"size":10.0,"side":"BUY"}
{"v":1,"type":"status","state":"connected","detail":"","ts_pub_ns":0}
```

- `book`: top N levels (default 10). Bids are sorted high to low, asks low to high. Sent on every book change for that asset.
- `status.state` is one of `connected`, `reconnecting`, `resync`.
- `seq` increases by exactly 1 per asset. On a gap, the consumer discards state for that asset until the next `book` message.

**Recordings:** gzip JSONL, one line per raw frame, `{"ts_recv_ns":int,"raw":"<original frame>"}`, files named `pm_<YYYYMMDD_HH>.jsonl.gz`.
