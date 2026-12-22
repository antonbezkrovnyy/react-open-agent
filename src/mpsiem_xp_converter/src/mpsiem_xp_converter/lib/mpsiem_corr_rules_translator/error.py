class TranslatorException(BaseException):
    def __init__(self, *args: object) -> None:
        super().__init__(*args)


class ParserException(TranslatorException):
    pass


class AstNotFoundException(TranslatorException):
    pass
