from pydantic import BaseModel


class Greeting(BaseModel):
    service: str
    message: str
