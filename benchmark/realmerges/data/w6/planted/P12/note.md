**a** changes the unit of `Spinner.interval` from milliseconds to seconds, like all other times in the library, and adapts `Spinner.render`.

**b** lets `Status` refresh once for each frame of its spinner. It calculates the rate as `1000 * speed / interval`, so it needs milliseconds.

**Together** the rate is a thousand times too high: 12500 refreshes per second instead of 12.5. The status looks right, but the refresh thread runs without a pause.

**In practice:** a changes all uses of the attribute that exist, and both units are plain floats without a comment.
