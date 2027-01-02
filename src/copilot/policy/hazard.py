"""What to do about gas, fire, illness, fuel burnt indoors, heat and cold. Fixed wording: never generated, never shortened by a model."""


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


def alert_text(emergency_number: str) -> str:
    """Whatever somebody asks while a gas sensor reacts. Readings could talk them out of leaving."""
    return f"A gas or smoke sensor is reacting. Act on that first. {gas_steps(emergency_number)}"


def not_over_text(emergency_number: str) -> str:
    """After an alert that went quiet, or a smell that somebody reported a moment ago."""
    return (
        "A gas or smoke sensor reacted, or somebody reported a smell, in the last half hour. "
        "I cannot tell you that it is over. A quiet sensor does not rule out gas. "
        "Do not operate any switches, appliances or flames. "
        "If you are outside, wait there until the fire service or the gas company lets you in. "
        f"If you still smell it, leave. From outside, call {emergency_number}.")


def fuel_text(emergency_number: str) -> str:
    """After CDC advice on carbon monoxide (DESIGN.md, section 14)."""
    return (
        "Burning coal, charcoal, wood, petrol or gas can give off carbon monoxide. It has no smell, it can kill, and I cannot measure it. "
        "Do not use a grill, a coal fire, a camping stove or a generator indoors, and do not heat rooms with a gas oven. "
        "Do not run a car or a generator in a garage, even with the door open. "
        "A gas water heater needs a pipe to the outside and a check every year. Until you are sure of both, do not use it. "
        f"If anyone has a headache, or feels dizzy, sick or sleepy, go outside now and call {emergency_number}.")


def heat_text(where: str, degrees: str, fan_helps: bool, fan_limit: str, emergency_number: str) -> str:
    """After WHO advice on heat (DESIGN.md, section 14)."""
    return (
        f"It is very hot: the sensor in the {where} shows {degrees}. Such heat can make people ill, and old people and small children first. "
        "Go to a cooler place for a few hours if you can, and drink water often. "
        + ("" if fan_helps else f"A fan does not help above {fan_limit}. It warms the body. ")
        + f"Look in on people who live alone. If anyone is confused, faints or feels very ill, call {emergency_number}.")


def cold_text(where: str, degrees: str, emergency_number: str) -> str:
    return (
        f"It is very cold: the sensor in the {where} shows {degrees}. Wear warm clothes, and stay together in one room or go to a warmer place. "
        "Do not burn coal, charcoal or gas to keep warm, and do not use a gas oven for it. That can give off carbon monoxide, which I cannot measure. "
        f"If anyone is confused or very sleepy, call {emergency_number}.")


def in_case_text(emergency_number: str) -> str:
    """Our word lists miss some emergencies. This stands beside every answer that may be one."""
    return (f"If you smell gas, see smoke or fire, or someone feels ill, do not wait for an answer from me. Leave the home and call {emergency_number} from outside.")


MOULD = ("Mould comes back until its cause is repaired, such as poor ventilation or a leak. Tell the building manager, with the button on this screen. "
         "I cannot see mould, and I cannot tell if it makes someone ill. If you worry about that, ask a doctor.")


def no_help_text(equipment: str, where: str) -> str:
    return (f"The {equipment} in the {where} is running, but the room is not changing. A window may be open, or it may need a service. "
            "If no window is open, tell the building manager.")
