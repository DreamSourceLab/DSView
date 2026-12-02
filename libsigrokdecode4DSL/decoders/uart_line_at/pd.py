##
## UART Line / AT Command protocol decoder for DSView/libsigrokdecode.
## Copyright (C) 2026 M. Recep Senbas
##
## This decoder is free software; you can redistribute it and/or modify it
## under the terms of the GNU General Public License, version 2 or later.
##

import sigrokdecode as srd


RX = 0
TX = 1
MAX_DIRECTIONS = 2


class Decoder(srd.Decoder):
    api_version = 3
    id = 'uart_line_at'
    name = 'UART Line / AT Command'
    longname = 'UART text lines and AT commands'
    desc = 'Groups UART ASCII bytes into CR/LF-delimited text lines.'
    license = 'gplv2+'
    inputs = ['uart']
    outputs = []
    tags = ['Embedded/industrial']

    options = (
        {'id': 'empty_lines', 'desc': 'Display empty lines?',
            'default': 'no', 'values': ('yes', 'no')},
        {'id': 'direction', 'desc': 'Prefix RX/TX direction?',
            'default': 'no', 'values': ('yes', 'no')},
        {'id': 'max_length', 'desc': 'Maximum line length',
            'default': 1024},
    )

    annotations = (
        ('line', 'UART text line'),
        ('warnings', 'Warnings'),
    )

    annotation_rows = (
        ('lines', 'UART / AT lines', (0,)),
        ('warnings', 'Warnings', (1,)),
    )

    def __init__(self):
        self.reset()

    def reset(self):
        self.buffers = [bytearray() for _ in range(MAX_DIRECTIONS)]
        self.starts = [None] * MAX_DIRECTIONS
        self.last_ends = [None] * MAX_DIRECTIONS
        self.last_was_cr = [False] * MAX_DIRECTIONS

    def start(self):
        self.out_ann = self.register(srd.OUTPUT_ANN)

    @staticmethod
    def _direction_index(rxtx):
        return rxtx if rxtx in (RX, TX) else RX

    @staticmethod
    def _render(data):
        parts = []
        for value in data:
            if 0x20 <= value <= 0x7e:
                parts.append(chr(value))
            elif value == 0x09:
                parts.append('\\t')
            else:
                parts.append('[%02X]' % value)
        return ''.join(parts)

    def _emit_line(self, direction, es):
        data = self.buffers[direction]
        if not data and self.options['empty_lines'] != 'yes':
            self.starts[direction] = None
            return

        text = self._render(data)
        if self.options['direction'] == 'yes':
            text = ('RX: ' if direction == RX else 'TX: ') + text

        ss = self.starts[direction]
        if ss is None:
            ss = es
        self.put(ss, es, self.out_ann, [0, [text]])
        self.buffers[direction] = bytearray()
        self.starts[direction] = None

    def decode(self, ss, es, data):
        ptype, rxtx, pdata = data
        if ptype != 'DATA':
            return

        direction = self._direction_index(rxtx)
        value = pdata[0]
        self.last_ends[direction] = es

        # CR terminates a line immediately. A following LF is consumed so a
        # CR+LF sequence produces one result row rather than two.
        if value == 0x0d:
            self._emit_line(direction, es)
            self.last_was_cr[direction] = True
            return

        if value == 0x0a:
            if self.last_was_cr[direction]:
                self.last_was_cr[direction] = False
                return
            self._emit_line(direction, es)
            return

        self.last_was_cr[direction] = False
        if self.starts[direction] is None:
            self.starts[direction] = ss

        self.buffers[direction].append(value)
        max_length = int(self.options['max_length'])
        if len(self.buffers[direction]) >= max_length:
            self._emit_line(direction, es)
            self.put(ss, es, self.out_ann,
                [1, ['Line exceeded %d bytes and was split' % max_length]])

    def end(self):
        # Preserve a final unterminated line when the capture ends.
        for direction in range(MAX_DIRECTIONS):
            if self.buffers[direction]:
                es = self.last_ends[direction]
                if es is not None:
                    self._emit_line(direction, es)
