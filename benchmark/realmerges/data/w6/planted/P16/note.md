**a** changes what `add_params_to_qs` does with a name that the query already has: the old value is replaced instead of kept beside the new one, because OAuth parameters must not be repeated.

**b** adds the argument `resource` to `ClientSecretJWT` and `PrivateKeyJWT`. It is appended to the token request with `add_params_to_qs`, in addition to the resources that the request already names. RFC 8707 allows this parameter several times.

**Together** the resource of the client removes the resources of the request, and the token is requested for too few resources.

**In practice:** the rule against repeated parameters holds for nearly all OAuth parameters, and `resource` is an exception that the author of the general helper need not think of.
