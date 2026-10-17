"""Independent line-list oracle for the font-free ASCII byte terminal."""


class ByteTerminalReference:
    def __init__(self, history_lines=4, columns=8, visible_lines=2):
        if history_lines < visible_lines or history_lines & (history_lines - 1):
            raise ValueError("history must be a power of two and fit the viewport")
        self.capacity = history_lines
        self.columns = columns
        self.visible_count = visible_lines
        self.lines = [[32] * columns]
        self.column = 0
        self.wrap_pending = False
        self.offset = 0
        self.accepted = []
        self.lines_created = 1

    def newline(self):
        self.lines_created += 1
        if self.offset:
            self.offset += 1
        self.lines.append([32] * self.columns)
        self.lines = self.lines[-self.capacity:]
        self.offset = min(self.offset, max(0, len(self.lines) - self.visible_count))
        self.column = 0
        self.wrap_pending = False

    def accept(self, byte):
        byte = ord(byte) if isinstance(byte, str) else byte
        self.accepted.append(byte)
        if byte in (10, 13):
            self.newline()
        elif byte == 8:
            if self.wrap_pending:
                self.wrap_pending = False
                self.lines[-1][self.columns - 1] = 32
            elif self.column:
                self.column -= 1
                self.lines[-1][self.column] = 32
        elif byte >= 32:
            if 65 <= byte <= 90:
                byte += 32
            if byte != 32 and not 97 <= byte <= 122:
                byte = 63
            if self.wrap_pending:
                self.newline()
            self.lines[-1][self.column] = byte
            if self.column == self.columns - 1:
                self.wrap_pending = True
            else:
                self.column += 1

    def scroll(self, delta):
        self.offset = max(0, min(self.offset + delta, max(0, len(self.lines) - self.visible_count)))

    def visible_lines(self):
        end = len(self.lines) - self.offset
        visible = self.lines[max(0, end - self.visible_count):end]
        return visible + [[32] * self.columns for _ in range(self.visible_count - len(visible))]

    def visible_bytes(self):
        return bytes(byte for line in self.visible_lines() for byte in line)

    def display_integer(self):
        return int.from_bytes(self.visible_bytes(), "little")


TerminalReference = ByteTerminalReference
