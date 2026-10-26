**b** makes the signing helpers of rfc7523 copy the claims before it adds a `jti`.

**a** adds `AssertionClient.assertion_id`, the `jti` of the last assertion.

**Compatible because** a now generates the `jti` itself and passes it on. It no longer depends on the signing function writing into its dict.
