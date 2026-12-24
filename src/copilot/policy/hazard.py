"""What to do about gas. Fixed wording: never generated, never shortened by a model."""


def gas_steps(emergency_number: str) -> str:
    return (
        "Do not operate any switches, appliances or flames. "
        "Open doors and windows if you can do so safely, then leave. "
        f"From outside, call {emergency_number}."
    )


def reported_smell_text(emergency_number: str) -> str:
    return f"You reported a smell of gas or smoke. Act on it, whatever the sensors show. {gas_steps(emergency_number)}"
