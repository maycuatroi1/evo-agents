from evo_agents.hub.server.decisions.service.likeness import same_question


def finding(code: str, case: str, anchor: str) -> str:
    report = code.split("-L")[0]
    path = f"qa/line-a/reports/check-2026-12-09/{report}.md"
    return (
        f"QA finding {code}, severity Low, line A.\n"
        f"QA report: {path} (https://git.lumenops.example/lumen/context/blob/58d3a36/{path}#{anchor}).\n"
        f"Test case: Done {report} #{case}.\n"
        "Evidence: none yet.\n"
        f"Line owner confirms finding {code}: right or rejected?"
    )


def test_findings_that_differ_only_in_their_codes_are_not_twins():
    first = finding("AC00031-L1", "3", "L45")
    assert same_question(first, first)
    assert not same_question(first, finding("AC00012-L1", "6", "L45"))
    assert not same_question(finding("AC00031-L2", "4", "L46"), finding("AC00048-L1", "4", "L34"))
    assert not same_question(first, finding("AC00031-L2", "4", "L46"))


def test_twins_that_name_the_same_things_still_match():
    assert same_question(
        "UC-ORD-7 lives in the northwind-mobile repo, outside lumen: implement it or skip it?",
        "Use case UC-ORD-7 is built in northwind-mobile, which is not a repo of project lumen. Should I build it here?",
    )
    assert not same_question("Merge PR #412 of lumen-web into dev?", "Merge PR #413 of lumen-web into dev?")
