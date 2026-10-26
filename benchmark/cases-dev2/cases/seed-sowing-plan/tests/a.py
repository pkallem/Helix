def test_running_low(run):
    run("add", "Mint", "5", "2024")
    assert run("take", "Mint", "2") == (0, ["3 left"])
    assert run("take", "Mint") == (0, ["2 left, order more"])
