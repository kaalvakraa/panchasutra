"""Live broker data for Panchasutra: one tick schema, one feed interface, a stream pool across brokers, REST budgets,
candles built from ticks, freshness tags and a push channel to the app.

Everything here works on the normalised Tick (schema.py) and never on a broker's own field names. Nothing here can
place, change or cancel an order: guard.py refuses every order, position and funds address and topic."""
