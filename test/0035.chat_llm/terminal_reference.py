"""Behavioral screen oracle; intentionally has no RTL state-machine logic."""
from pathlib import Path
import json


FONT = json.loads((Path(__file__).with_name("font5x7.json")).read_text())


class TerminalReference:
    def __init__(self, history_lines=16):
        if history_lines < 8 or history_lines & (history_lines - 1):
            raise ValueError("history must be a power of two and at least eight")
        self.capacity = history_lines
        self.lines = [[" "] * 10]
        self.column = 0
        self.wrap_pending = False
        self.offset = 0
        self.accepted = []

    def newline(self):
        if self.offset:
            self.offset += 1
        self.lines.append([" "] * 10)
        self.lines = self.lines[-self.capacity:]
        self.offset = min(self.offset, max(0, len(self.lines) - 8))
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
                self.lines[-1][9] = " "
            elif self.column:
                self.column -= 1
                self.lines[-1][self.column] = " "
        elif byte >= 32:
            character = chr(byte).lower()
            if character not in FONT["rows"]:
                character = "?"
            if self.wrap_pending:
                self.newline()
            self.lines[-1][self.column] = character
            if self.column == 9:
                self.wrap_pending = True
            else:
                self.column += 1

    def scroll(self, delta):
        self.offset = max(0, min(self.offset + delta, max(0, len(self.lines) - 8)))

    def visible_lines(self):
        end = len(self.lines) - self.offset
        visible = self.lines[max(0, end - 8):end]
        return visible + [[" "] * 10 for _ in range(8 - len(visible))]

    def bitmap(self):
        result = [0] * 4096
        for line_index, line in enumerate(self.visible_lines()):
            for column, character in enumerate(line):
                for row, bits in enumerate(FONT["rows"][character]):
                    for bit, value in enumerate(bits):
                        result[(line_index * 8 + row) * 64 + column * 6 + bit] = int(value)
        return result

    def bitmap_integer(self):
        return sum(value << index for index, value in enumerate(self.bitmap()))
