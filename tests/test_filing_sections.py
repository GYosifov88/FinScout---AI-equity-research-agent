from app.tools.filing_sections import extract_sections, html_to_text
from tests.edgar_fixtures import fixture_bytes


def sections(form: str, name: str) -> dict:
    return {s.name: s.text for s in extract_sections(form, html_to_text(fixture_bytes(name)))}


def test_text_keeps_split_words_and_drops_hidden_xbrl():
    text = html_to_text(fixture_bytes("filing_10k.htm"))
    assert "Item 1A. Risk Factors" in text.splitlines()
    assert "demand, supply and pricing could change" in text  # source newline is just a space
    assert "HIDDEN-XBRL" not in text


def test_10k_sections_skip_the_table_of_contents():
    found = sections("10-K", "filing_10k.htm")
    assert set(found) == {"business", "risk_factors", "mdna"}
    assert found["business"].startswith("Item 1. Business\nBusiness paragraph 0")
    assert "Business paragraph 29" in found["business"]
    assert "Risk paragraph" not in found["business"]
    assert found["risk_factors"].startswith("Item 1A. Risk Factors\nRisk paragraph 0")
    assert "Risk paragraph 29" in found["risk_factors"]
    assert "Unresolved Staff Comments" not in found["risk_factors"]
    assert found["mdna"].startswith("ITEM 7.")
    assert "Market paragraph" not in found["mdna"]


def test_10q_keeps_a_short_risk_factors_update():
    found = sections("10-Q", "filing_10q.htm")
    assert set(found) == {"mdna", "risk_factors"}
    assert "Quarter paragraph 29" in found["mdna"]
    assert found["risk_factors"].endswith("elsewhere in this quarterly report.")


def test_section_incorporated_by_reference_adds_the_whole_document():
    risk = "Item 1A. Risk Factors\n" + "A risk.\n" * 400 + "Item 1B. Unresolved\n"
    stub = "Item 7. Management's Discussion and Analysis\nSee pages 46-160.\nItem 8. Statements\n"
    business = "Item 1. Business\n" + "We sell things.\n" * 200
    found = extract_sections("10-K", business + risk + stub + "The actual analysis.")
    assert [s.name for s in found] == ["business", "risk_factors", "full_document"]
    assert found[-1].text.endswith("The actual analysis.")


def test_combined_business_and_properties_heading():
    body = "We drill for oil.\n" * 200
    text = f"Items 1 and 2. Business and Properties\n{body}Item 1A. Risk Factors\nA risk."
    found = {s.name: s.text for s in extract_sections("10-K", text)}
    assert found["business"].startswith("Items 1 and 2.")
    assert "A risk." not in found["business"]


def test_missing_business_section_adds_the_whole_document():
    risk = "Item 1A. Risk Factors\n" + "A risk.\n" * 400 + "Item 1B. Unresolved\n"
    mdna = "Item 7. Management's Discussion\n" + "Sales rose.\n" * 300 + "Item 8. Statements"
    found = extract_sections("10-K", "Who we are\nWe sell things.\n" + risk + mdna)
    assert [s.name for s in found] == ["risk_factors", "mdna", "full_document"]


def test_no_item_headings_falls_back_to_the_whole_document():
    found = extract_sections("10-Q", "Our business\nIt went well.")
    assert [s.name for s in found] == ["full_document"]
    assert extract_sections("10-Q", "") == []
