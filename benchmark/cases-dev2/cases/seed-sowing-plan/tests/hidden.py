def test_sow_then_take(run, tmp_path):
    run("add", "Mint", "6", "2024")
    plan = tmp_path / "plan.txt"
    plan.write_text("3 Mint\n")
    assert run("sow", str(plan)) == (0, ["sown: Mint"])
    assert run("take", "Mint") == (0, ["2 left, order more"])
