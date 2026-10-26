**b** makes `ProgressBar.finish` set the position to the length. Before, a bar that was finished early showed `100%` next to `7/10`.

**a** adds `ProgressBar.skipped`, the number of steps that were left out when the bar was finished early. It is the difference between the length and the position after `finish`.

**Together** the difference is always 0, so `skipped` never reports anything.

**In practice:** b regards the position as something to display, a regards it as a count of finished steps. Until now it was both.
