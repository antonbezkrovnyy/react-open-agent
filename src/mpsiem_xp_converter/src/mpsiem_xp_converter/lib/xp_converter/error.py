class UnsupportedException(Exception):
    def __init__(self, *args: object) -> None:
        super().__init__(*args)


class ConverterException(Exception):
    def __init__(self, *args: object) -> None:
        super().__init__(*args)
