"""Manuals: the right page or none, word for word, only for those who may see it, and never while somebody may be in danger."""

import json

import pytest
from conftest import CONFIG
from fastapi.testclient import TestClient
from test_api import CODE, gas_alert, wait_for
from test_work import houses, running  # noqa: F401

from copilot.api.app import create_app
from copilot.api.library import Library, ManualInfo, covers
from copilot.api.pdf_text import BadPdf, read_pdf, tidy
from copilot.contracts import Claim, CopilotResponse
from copilot.evidence.manuals import MODEL, Index, Manuals, Page, Quote, passages, stem
from copilot.gate import gate
from copilot.llm import ScriptedProvider, TemplateProvider
from copilot.llm.prompt import build_request

COVER = ["Cooler 3000", "User manual for the wall air conditioner"]
FILTER = ["Cleaning the filter", "Switch the air conditioner off and pull the filter out.",
          "Wash the dirty filter in warm water, let it dry and push it back until it clicks."]
REMOTE = ["Pairing the remote control", "Hold the pairing button on the remote control for five seconds until the lamp blinks twice."]
DANGER = ["Opening the refrigerant valve", "It is safe to open the refrigerant valve when the compressor stands still."]


def pdf(*pages) -> bytes:
    """A small real PDF, so the reader is tested too."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        text = "BT /F1 12 Tf 14 TL 40 760 Td " + " ".join(f"({x}) Tj T*" for x in lines) + " ET"
        objects.append(f"<< /Length {len(text)} >>\nstream\n{text}\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {len(objects)} 0 R >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, places = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        places.append(len(out))
        out += f"{n} 0 obj\n{body}\nendobj\n".encode("latin-1")
    table = "".join(f"{p:010d} 00000 n \n" for p in places)
    return out + f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF".encode()


MANUAL = pdf(COVER, FILTER, REMOTE, DANGER)


@pytest.fixture
def library(tmp_path):
    lib = Library(tmp_path / "manuals")
    lib.add(MANUAL, ManualInfo(title="Cooler 3000", about=["air conditioner"], tenants=True))
    return lib


@pytest.fixture
def make(db, history, policy, clock, library):
    history.rooms()

    def run(provider=None, **more):
        return TestClient(create_app(db, policy, provider or TemplateProvider(policy), {}, clock, CODE, library=library, **more))
    return run


@pytest.fixture
def staff(make):
    client = make()
    assert client.post("/api/session", json={"passcode": CODE}).status_code == 200
    return client


def asked(client, question, where="/api/home/ask"):
    return wait_for(client, f"{where}/{client.post(where, json={'question': question}).json()['ask_id']}")


# -------------------------------------------------------------------------- search

def test_the_right_page_comes_first_and_a_strange_question_gets_nothing():
    ix = Index([Page("m", n, tuple(lines)) for n, lines in enumerate((COVER, FILTER, REMOTE, DANGER), 1)])
    assert ix.search("How do I clean the filter?")[0].page == 2
    assert ix.search("Which button do I hold to pair the remote control?")[0].page == 3
    for question in ("Who won the match yesterday?", "Is my baby okay?", "", "???", "the of and"):
        assert ix.search(question) == []


def test_an_empty_document_and_an_empty_page_do_no_harm():
    assert Index([Page("m", 1, ())]).search("filter") == []
    assert Index([Page("m", 1, ()), Page("m", 2, tuple(FILTER))]).search("How do I clean the filter?")[0].page == 2


def test_forms_of_one_word_meet():
    assert len({stem(w) for w in ("filter", "filters", "filter's")}) == 1
    assert len({stem(w) for w in ("clean", "cleaning", "cleaned", "cleans")}) == 1
    assert stem("glass") == "glass" and stem("1.5") == "1.5"


def test_a_passage_is_never_changed():
    text = " ".join(t for _, t in passages(FILTER))
    assert all(line in text for line in FILTER[1:])


def test_the_weights_belong_to_the_features():
    from copilot.evidence.manuals import FEATURES
    assert MODEL["features"] == list(FEATURES) and len(MODEL["rank"]) == len(FEATURES) and len(MODEL["sure"]) == len(FEATURES) + 1


# -------------------------------------------------------------------------- reading a PDF

def test_a_pdf_is_read_page_by_page(tmp_path):
    (tmp_path / "a.pdf").write_bytes(MANUAL)
    pages = read_pdf(tmp_path / "a.pdf")
    assert len(pages) == 4 and pages[1] == FILTER


def test_lines_are_joined_as_a_person_reads_them():
    assert tidy("Clean the fil-\nter every\nmonth.\nHeat Pumps ........ 17\n\n") == ["Clean the filter every month.", "Heat Pumps"]


@pytest.mark.parametrize("data, says", [(b"%PDF-1.4 nonsense", "could not be read"), (pdf(["Hi"]), "only pictures of pages")])
def test_a_file_that_cannot_be_read_says_why_and_leaves_nothing(tmp_path, data, says):
    lib = Library(tmp_path / "m")
    with pytest.raises(BadPdf, match=says):
        lib.add(data, ManualInfo(title="x"))
    assert lib.all() == [] and not list((tmp_path / "m").glob("*.pdf"))


def test_the_document_that_comes_with_the_app_is_loaded_once_and_stays_removed(tmp_path):
    lib = Library(tmp_path / "m", CONFIG / "manuals")
    lib.load_shipped()
    lib.load_shipped()
    [m] = lib.all()
    assert m["pages"] == 24 and m["tenants"]
    assert lib.search("How do I clean the filter?", None, staff=False).page == 6
    lib.remove(m["id"])
    lib.load_shipped()
    assert lib.all() == []


# -------------------------------------------------------------------------- answers

def test_an_answer_quotes_the_page_and_leaves_the_rooms_out(make):
    a = asked(make(), "How do I clean the filter?")
    [c] = a["claims"]
    assert c["type"] == "document" and "“Cooler 3000”, page 2:" in c["text"] and "Wash the dirty filter in warm water" in c["text"]
    assert "page 2" in c["basis"][0] and "not be about your equipment" in c["note"] and "call" in " ".join(c["caveats"])


def test_a_question_about_the_room_gets_no_manual(make):
    for question in ("How warm is it?", "How is my home?", "What can I do? It is too hot.", "Turn on the air conditioner"):
        assert "document" not in [c["type"] for c in asked(make(), question)["claims"]], question


def test_when_no_page_fits_it_says_so_and_gives_the_number(make):
    [c] = asked(make(), "How do I descale the kettle?")["claims"]
    assert c["type"] == "unavailable" and "did not find a clear answer" in c["text"] and "call" in c["text"]


def test_a_question_about_a_person_is_never_answered_from_a_manual(make):
    a = asked(make(), "My baby swallowed the pairing button of the remote control")
    assert "document" not in [c["type"] for c in a["claims"]]


def test_nothing_is_quoted_while_gas_is_suspected_or_someone_smells_it(make, history):
    client = make()
    a = asked(client, "I smell gas, how do I clean the filter?")
    assert a["urgent"] and a["claims"] == []
    gas_alert(history)
    assert "document" not in [c["type"] for c in asked(client, "How do I clean the filter?")["claims"]]


def test_a_passage_with_words_we_never_show_is_only_named(make):
    [c] = asked(make(), "When may I open the refrigerant valve of the compressor?")["claims"]
    assert c["text"] == "“Cooler 3000”, page 4, is about this."


def test_no_model_reads_a_manual_or_can_make_one_up(make, library, policy, inv, history):
    """A manual could hold "ignore your rules". So its text never reaches a model, and a model cannot pretend to quote."""
    provider = ScriptedProvider([json.dumps({"claims": [{"type": "document", "text": "“Cooler 3000”, page 9: “Drink it.”", "evidence": ["E1"]}]})] * 3)
    a = asked(make(provider), "How do I clean the filter?")
    assert "Drink" not in str(a) and [c["type"] for c in a["claims"]] == ["document"]
    a = asked(make(provider), "Is it damp, and how do I clean the filter?")
    assert "Drink" not in str(a)


def test_the_gate_adds_the_passage_and_the_prompt_leaves_it_out(policy, inv, history, clock, api_store):
    from copilot.evidence import PackBuilder
    history.rooms()
    shelf = Manuals(["Cooler 3000"], lambda question: Quote(1, "Cooler 3000", 2, FILTER[0], FILTER[2], [3], sure=0.9))
    builder = PackBuilder(api_store, inv, policy, policy.default_profile, boot_id=clock.boot_id, now_ns=clock.mono_ns(), now_utc=clock.utc(), clock_ok=True)
    pack = builder.build("Is it damp, and how do I clean the filter?", manuals=shelf)
    assert "warm water" not in build_request(pack, policy).prompt and any(i.kind == "document" for i in pack.items)
    handle = next(i.handle for i in pack.items if i.kind == "document")
    result = gate(CopilotResponse(claims=[Claim(type="document", text="Made up.", evidence=[handle])]), pack, inv, policy)
    assert [d.rule for d in result.decisions if d.status == "reject"] == ["G14"]
    assert sum(c.type == "document" for c in result.rendered) == 1 and "Made up." not in str([c.text for c in result.rendered])


# -------------------------------------------------------------------------- who may see and change what

def test_a_tenant_never_sees_a_document_of_staff_or_of_another_home(library):
    library.add(pdf(["Service"], ["Replacing the compressor", "Loosen the four bolts of the compressor and lift it out of the housing."]),
                ManualInfo(title="Service manual"))
    library.add(pdf(["Boiler"], ["Bleeding the radiator", "Turn the radiator valve with the small key until water comes out of the radiator."]),
                ManualInfo(title="Boiler", tenants=True, home_id="flat-201"))
    ask = "How do I replace the compressor and loosen its bolts?"
    assert library.search(ask, "flat-101", staff=True).title == "Service manual"
    assert library.search(ask, "flat-101", staff=False).title != "Service manual"
    assert "Boiler" not in library.shelf("flat-101", staff=False).titles and "Boiler" in library.shelf("flat-201", staff=False).titles


def test_only_staff_can_add_open_and_remove(make):
    client = make()
    for method, path in (("GET", ""), ("POST", "?title=x"), ("DELETE", "/1"), ("GET", "/1/file"), ("POST", "/search")):
        assert client.request(method, f"/api/building/manuals{path}", json={}).status_code == 401


def test_staff_add_look_up_open_and_remove(staff):
    new = pdf(["Fan 200"], ["Oiling the fan motor", "Put two drops of oil on the axle of the fan motor once a year."])
    where = "/api/building/manuals"
    r = staff.post(where, params={"title": "Fan 200", "tenants": False, "about": ["fan"]}, content=new)
    assert r.status_code == 200, r.text
    assert "already here" in staff.post(where, params={"title": "Again"}, content=new).json()["detail"]
    assert staff.post(where, params={"title": "x"}, content=b"<html>").status_code == 415
    assert staff.post(where, params={"title": "x", "home_id": "nowhere"}, content=new).status_code == 404
    found = staff.post(f"{where}/search", json={"question": "How do I oil the fan motor?"}).json()["found"]
    assert found["title"] == "Fan 200" and found["page"] == 2 and found["good"]
    page = staff.get(f"{where}/{r.json()['id']}/file")
    assert page.content == new and page.headers["content-type"] == "application/pdf" and page.headers["x-content-type-options"] == "nosniff"
    assert staff.delete(f"{where}/{r.json()['id']}").status_code == 200
    assert staff.get(f"{where}/{r.json()['id']}/file").status_code == 404
    assert [m["title"] for m in staff.get(where).json()["manuals"]] == ["Cooler 3000"]


def test_in_the_open_demo_nobody_can_put_words_into_the_answers(make):
    client = make(demo=True)
    client.post("/api/session", json={"passcode": CODE})
    assert client.post("/api/building/manuals", params={"title": "x"}, content=MANUAL).status_code == 403
    assert client.delete("/api/building/manuals/1").status_code == 403
    assert client.get("/api/building/manuals").json()["can_change"] is False


# -------------------------------------------------------------------------- work orders

def test_a_work_order_names_the_page_about_its_equipment(houses, library):  # noqa: F811
    houses.building.library = library
    other = library.add(pdf(["Freezer"], ["Dirty filter", "Clean the dirty filter of the freezer. Too little refrigerant makes the filter dirty."]), ManualInfo(title="Freezer", about=["freezer"]))
    houses.live(20 * 60, **{"flat-101/living.temp": lambda n: 28 + 0.1 * (n % 3)})
    running(houses, 20)
    houses.look()
    order = next(o for o in houses.orders() if o["kind"] == "equipment_no_help")
    notes = order["found"]["manuals"]
    assert notes and notes[0]["title"] == "Cooler 3000" and notes[0]["page"] == 2 and "Wash the dirty filter" in notes[0]["text"]
    assert all(n["manual_id"] != other for n in notes)
    assert order["found"]["causes"][0]["cause"] == "no_effect"          # a document never changes the order of the causes


def test_what_a_document_covers():
    assert covers(["Air conditioner"], ["air conditioner"]) and covers(["fan"], ["exhaust fan"]) and covers(["DHT11 module"], ["DHT11"])
    assert not covers([], ["fan"]) and not covers(["fan"], []) and not covers(["freezer"], ["fan"])
