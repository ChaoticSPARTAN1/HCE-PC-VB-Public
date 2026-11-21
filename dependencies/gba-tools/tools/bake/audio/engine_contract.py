"""Compile owned vehicle attachment sound-scale inputs and phase modifiers.

Only the simple constant-times-input attachment functions currently present in
the owned vehicle tags are accepted. Unsupported simulation inputs stay named
in the receipt; they are not replaced with invented throttle curves.
"""
import struct

REVISION = 'source-engine-scale-v1'


def value(cache, at, field, kind, fmt):
    return struct.unpack(fmt, cache.read(at + cache.fields(kind)[field], struct.calcsize(fmt)))[0]


def attachment(cache, vehicle, at):
    primary = value(cache, at, 'primary scale', 'ObjectAttachment', '<H')
    functions = cache.block(vehicle.address + cache.fields('Object')['functions'], 'ObjectFunction', 32)
    out = dict(revision=REVISION, primary_scale=primary, input=0, supported=True)
    if not primary:
        out['constant'] = 1
        return out
    function = functions[primary - 1]
    integer = lambda key: value(cache, function, key, 'ObjectFunction', '<H')
    number = lambda key: value(cache, function, key, 'ObjectFunction', '<f')
    selected = integer('scale function by')
    if not 1 <= selected <= 4:
        raise ValueError('Engine scale requires a direct incoming function')
    incoming = value(cache, vehicle.address, 'vehicle %s in' % 'abcd'[selected - 1], 'Vehicle', '<H')
    bounds = struct.unpack('<2f', cache.read(function + cache.fields('ObjectFunction')['bounds'], 8))
    if incoming in (1, 35) and (integer('function') != 0 or integer('map to') != 0 or integer('add') or
        integer('scale result by') or integer('step count') > 1 or integer('sawtooth count') or
        number('wobble magnitude') or number('square wave threshold') or
        number('scale by') not in (0, 1) or bounds != (0, 1) or
        value(cache, function, 'flags', 'ObjectFunction', '<I') & 3):
        raise ValueError('Unsupported engine object-function transform: ' + vehicle.name + ' function ' + str(primary - 1))
    out.update(input=incoming, function_index=primary - 1, incoming_index=selected - 1,
               turn_off_with=value(cache, function, 'turn off with', 'ObjectFunction', '<h'),
               supported=incoming in (1, 35), usage=cache.string(function + cache.fields('ObjectFunction')['usage']))
    if incoming not in (1, 35):
        out['limitation'] = 'Runtime does not export source hover/boost state; retain zero-scale pitch without fabricating modulation'
    return out


def phase(cache, sound):
    return {key.replace(' ', '_'): value(cache, sound.address, key, 'Sound', '<f')
            for key in ('zero pitch modifier', 'one pitch modifier', 'zero gain modifier', 'one gain modifier')}
