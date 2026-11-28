from app.schemas.greeting import Greeting


def build_greeting(service: str) -> Greeting:
    return Greeting(service=service, message=f"Hello from {service}")
