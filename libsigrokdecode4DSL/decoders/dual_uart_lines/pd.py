##
## Dual UART Lines protocol decoder for DSView/libsigrokdecode.
## Copyright (C) 2026 M. Recep Senbas
##
## This decoder is free software; you can redistribute it and/or modify it
## under the terms of the GNU General Public License, version 2 or later.
##

import sigrokdecode as srd


class SamplerateError(Exception):
    pass


class Decoder(srd.Decoder):
    api_version = 3
    id = 'dual_uart_lines'
    name = 'Dual UART Lines'
    longname = 'Dual-channel UART text line viewer'
    desc = 'Decodes two UART channels into one chronological text-line stream.'
    license = 'gplv2+'
    inputs = ['logic']
    outputs = []
    tags = ['Embedded/industrial']

    channels = (
        {'id': 'ch0', 'name': 'UART CH0',
            'desc': 'First UART signal',
            'idn': 'dec_dual_uart_lines_chan_ch0'},
        {'id': 'ch1', 'name': 'UART CH1',
            'desc': 'Second UART signal',
            'idn': 'dec_dual_uart_lines_chan_ch1'},
    )

    options = (
        {'id': 'baudrate', 'desc': 'Baud rate', 'default': 115200},
        {'id': 'num_data_bits', 'desc': 'Data bits', 'default': 8,
            'values': (5, 6, 7, 8, 9)},
        {'id': 'parity_type', 'desc': 'Parity type', 'default': 'none',
            'values': ('none', 'odd', 'even')},
        {'id': 'invert_ch0', 'desc': 'Invert CH0?', 'default': 'no',
            'values': ('yes', 'no')},
        {'id': 'invert_ch1', 'desc': 'Invert CH1?', 'default': 'no',
            'values': ('yes', 'no')},
        {'id': 'empty_lines', 'desc': 'Display empty lines?',
            'default': 'no', 'values': ('yes', 'no')},
        {'id': 'packet_gap_ms', 'desc': 'New packet gap (ms)',
            'default': 10},
        {'id': 'max_length', 'desc': 'Maximum line length',
            'default': 1024},
    )

    annotations = (
        ('0', 'time', 'Packet time'),
        ('106', 'ch0-channel', 'UART CH0 channel'),
        ('108', 'ch1-channel', 'UART CH1 channel'),
        ('106', 'ch0-message', 'UART CH0 message'),
        ('108', 'ch1-message', 'UART CH1 message'),
        ('1000', 'warnings', 'Warnings'),
    )

    annotation_rows = (
        ('time', 'Time', (0,)),
        ('channel', 'Channel', (1, 2)),
        ('message', 'Message', (3, 4)),
        ('warnings', 'Warnings', (5,)),
    )

    def __init__(self):
        self.reset()

    def reset(self):
        self.samplerate = None
        self.bit_width = None
        self.states = [self._new_state(), self._new_state()]
        self.buffers = [bytearray(), bytearray()]
        self.line_starts = [None, None]
        self.last_was_cr = [False, False]
        self.packet_starts = [None, None]
        self.last_line_ends = [None, None]
        self.time_origin = None

    @staticmethod
    def _new_state():
        return {
            'active': False,
            'start': None,
            'target': None,
            'phase': 'idle',
            'bit_index': 0,
            'value': 0,
            'ones': 0,
        }

    def metadata(self, key, value):
        if key == srd.SRD_CONF_SAMPLERATE:
            self.samplerate = value

    def start(self):
        self.out_ann = self.register(srd.OUTPUT_ANN)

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

    def _emit_line(self, channel, es):
        data = self.buffers[channel]
        if not data and self.options['empty_lines'] != 'yes':
            self.line_starts[channel] = None
            return

        payload = self._render(data)
        ss = self.line_starts[channel]
        if ss is None:
            ss = es

        gap_samples = int(
            float(self.options['packet_gap_ms']) * self.samplerate / 1000.0)
        last_end = self.last_line_ends[channel]
        if last_end is None or ss - last_end > gap_samples:
            self.packet_starts[channel] = ss

        packet_start = self.packet_starts[channel]
        if self.time_origin is None:
            self.time_origin = packet_start
        relative_ms = (
            (packet_start - self.time_origin) * 1000.0 / self.samplerate)
        time_text = '%010.3f ms' % relative_ms
        channel_text = 'CH%d' % channel

        # All three annotations use the same sample range, so DSView renders
        # them as one result row in three independently hideable columns.
        self.put(ss, es, self.out_ann, [0, [time_text]])
        self.put(ss, es, self.out_ann, [1 + channel, [channel_text]])
        self.put(ss, es, self.out_ann, [3 + channel, [payload]])
        self.last_line_ends[channel] = es
        self.buffers[channel] = bytearray()
        self.line_starts[channel] = None

    def _feed_byte(self, channel, value, ss, es):
        if value == 0x0d:
            self._emit_line(channel, es)
            self.last_was_cr[channel] = True
            return

        if value == 0x0a:
            if self.last_was_cr[channel]:
                self.last_was_cr[channel] = False
                return
            self._emit_line(channel, es)
            return

        self.last_was_cr[channel] = False
        if self.line_starts[channel] is None:
            self.line_starts[channel] = ss
        self.buffers[channel].append(value)

        max_length = int(self.options['max_length'])
        if len(self.buffers[channel]) >= max_length:
            self._emit_line(channel, es)
            self.put(ss, es, self.out_ann,
                [5, ['CH%d line exceeded %d bytes and was split' %
                    (channel, max_length)]])

    def _start_frame(self, channel):
        state = self.states[channel]
        state.update({
            'active': True,
            'start': self.samplenum,
            'target': self.samplenum + int(round(1.5 * self.bit_width)),
            'phase': 'data',
            'bit_index': 0,
            'value': 0,
            'ones': 0,
        })

    def _logical_level(self, channel, physical):
        invert = self.options['invert_ch%d' % channel] == 'yes'
        return physical ^ int(invert)

    def _sample_channel(self, channel, physical):
        state = self.states[channel]
        logical = self._logical_level(channel, physical)

        if state['phase'] == 'data':
            state['value'] |= logical << state['bit_index']
            state['ones'] += logical
            state['bit_index'] += 1
            if state['bit_index'] >= int(self.options['num_data_bits']):
                if self.options['parity_type'] == 'none':
                    state['phase'] = 'stop'
                else:
                    state['phase'] = 'parity'
            state['target'] += int(round(self.bit_width))
            return

        if state['phase'] == 'parity':
            total_ones = state['ones'] + logical
            parity = self.options['parity_type']
            valid = ((total_ones % 2) == 0) if parity == 'even' \
                else ((total_ones % 2) == 1)
            if not valid:
                self.put(state['start'], self.samplenum, self.out_ann,
                    [5, ['CH%d parity error' % channel]])
            state['phase'] = 'stop'
            state['target'] += int(round(self.bit_width))
            return

        # Stop bit. Deliver valid data even if the stop bit is malformed, but
        # make the framing problem visible in the warnings row.
        if logical != 1:
            self.put(state['start'], self.samplenum, self.out_ann,
                [5, ['CH%d stop-bit error' % channel]])
        self._feed_byte(channel, state['value'],
            state['start'], self.samplenum)
        state['active'] = False
        state['phase'] = 'idle'
        state['target'] = None

    def _advance_to(self, limit, levels):
        # Consume all scheduled mid-bit samples before the next physical edge.
        # UART data is stable between edges, so the last observed pin level is
        # valid for every sample point in this interval.
        for channel, state in enumerate(self.states):
            while state['active'] and state['target'] < limit:
                self._sample_channel(channel, levels[channel])

    def decode(self):
        if not self.samplerate:
            raise SamplerateError('Cannot decode without samplerate.')

        baudrate = int(self.options['baudrate'])
        if baudrate <= 0:
            raise SamplerateError('Baud rate must be greater than zero.')
        self.bit_width = float(self.samplerate) / baudrate

        # Seed the two physical input levels before asking for edge events.
        # DSView 1.3.2 requires this initial unconditional sample for custom
        # multi-channel decoders; its built-in USB decoder uses the same
        # sequence.
        (ch0, ch1) = self.wait()
        levels = (ch0, ch1)
        while True:
            (ch0, ch1) = self.wait([{0: 'e'}, {1: 'e'}])
            pins = (ch0, ch1)
            self._advance_to(self.samplenum, levels)

            for channel, state in enumerate(self.states):
                old_logical = self._logical_level(channel, levels[channel])
                new_logical = self._logical_level(channel, pins[channel])
                if not state['active'] and old_logical == 1 and new_logical == 0:
                    self._start_frame(channel)

            levels = pins

    def end(self):
        # Finish a frame whose final stop bit did not produce another edge.
        active_targets = [s['target'] for s in self.states if s['active']]
        if active_targets and self.bit_width:
            levels = []
            for channel in range(2):
                invert = self.options['invert_ch%d' % channel] == 'yes'
                levels.append(0 if invert else 1)
            limit = max(active_targets) + int(round(2 * self.bit_width))
            self._advance_to(limit, levels)
        for channel in range(2):
            if self.buffers[channel]:
                self._emit_line(channel, self.samplenum)
