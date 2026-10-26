**b** makes the signing helpers of rfc7523 copy the claims before it adds the generated `jti`. Before, the caller's dict was changed, and a dict that is used for several assertions sent the same `jti` each time.

**a** adds `AssertionClient.assertion_id`. It passes its own copy of the claims to the signing function and reads the generated `jti` from it afterwards.

**Together** the `jti` never arrives in a's dict, and `assertion_id` is always `None`, unless the user gave a `jti`. The request itself is fine.

**In practice:** b fixes a real side effect, and a uses the same side effect because the function has no other way to return the identifier.
