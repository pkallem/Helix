def test_sow(run, tmp_path):
    run("add", "Tomato Roma", "4", "2024")
    run("add", "Mint", "1", "2024")
    plan = tmp_path / "plan.txt"
    plan.write_text("1 Tomato Roma\n1 Mint\n")
    assert run("sow", str(plan)) == (0, ["sown: Tomato Roma", "sown: Mint"])
    assert run("sow", str(plan)) == (1, [])
    assert run("list") == (0, ["Mint\t0\t2024", "Tomato Roma\t3\t2024"])
