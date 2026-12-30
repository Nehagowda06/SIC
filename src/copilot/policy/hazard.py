"""What to do about gas, or when someone feels ill. Fixed wording: never generated, never shortened by a model."""


FIRST_STEP = "Do not operate any switches, appliances or flames. "


def what_happened(alert_text: str) -> str:
    """An alert without the steps. The steps are for the people in the home; the dashboard says what is going on."""
    return alert_text.partition(FIRST_STEP)[0].rstrip()


def gas_steps(emergency_number: str) -> str:
    return (
        f"{FIRST_STEP}"
        "Open doors and windows if you can do so safely, then leave. "
        f"From outside, call {emergency_number}."
    )


def reported_smell_text(emergency_number: str) -> str:
    return f"You reported a smell of gas or smoke. Act on it, whatever the sensors show. {gas_steps(emergency_number)}"


def fire_text(emergency_number: str) -> str:
    """After the advice of fire services (DESIGN.md, section 14). Unlike for gas, doors are closed and not opened."""
    return ("You reported fire or smoke. Act on it, whatever the sensors show. "
            "Do not stop to pick things up. Get everyone out now. Stay low if there is smoke. "
            f"Close doors behind you. From outside, call {emergency_number}. Do not go back in.")


def unwell_text(emergency_number: str) -> str:
    """After NHS advice on carbon monoxide and on heat exhaustion (DESIGN.md, section 14)."""
    return (
        "I cannot tell why someone feels ill. It may be the air, and my sensors cannot rule that out. "
        f"If anyone faints, is confused, has chest pain or cannot breathe well, call {emergency_number} now. "
        "Go outside into fresh air. Take everyone with you. "
        "Do not go back in until you have had medical advice. "
        "If it is hot, rest in the shade and sip water."
    )
