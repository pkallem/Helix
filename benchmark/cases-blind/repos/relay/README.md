# relay

In-process message bus. `Bus.publish` puts a message in a queue, `Bus.run` hands the queued messages to the
handlers subscribed to their topic. A message is a dict with `id`, `topic` and `body`.
