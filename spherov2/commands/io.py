import struct
from enum import IntFlag, IntEnum

from spherov2.commands import Commands
from spherov2.helper import to_bytes, to_int, to_text_bytes, bound_value


class AudioPlaybackModes(IntFlag):
    PLAY_IMMEDIATELY = 0x0  # 0b0
    PLAY_ONLY_IF_NOT_PLAYING = 0x1  # 0b1
    PLAY_AFTER_CURRENT_SOUND = 0x2  # 0b10


class UsbConnectionStatus(IntEnum):
    UNKNOWN = 0
    CONNECTED_BUT_NOT_READY = 1
    CONNECTED_AND_READY = 2
    DISCONNECTED = 3


class FadeOverrideOptions(IntEnum):
    NONE = 0
    NO_FADING = 1
    FADING_ANIMATIONS = 2


class SpecdrumsColorPaletteIndicies(IntEnum):
    DEFAULT = 0
    MIDI = 1


class FrameInfoTypes(IntEnum):
    COMPRESSED_FRAME_PLAYER_INFO_TYPE_8_BIT = 0
    COMPRESSED_FRAME_PLAYER_INFO_TYPE_16_BIT = 1
    COMPRESSED_FRAME_PLAYER_INFO_TYPE_32_BIT = 2
    COMPRESSED_FRAME_PLAYER_INFO_TYPE_64_BIT = 3


class FrameRotationOptions(IntEnum):
    NORMAL = 0
    ROTATE_90_DEGREES = 1
    ROTATE_180_DEGREES = 2
    ROTATE_270_DEGREES = 3


class TextScrollingReasonCodes(IntEnum):
    DONE = 0
    LOOPING = 1


class IO(Commands):
    _did = 26

    @staticmethod
    def set_led(toy, led, r, g, b, proc=None):
        """Payload layout from the official app (4 bytes); the meaning of each byte is not confirmed."""
        toy._execute(IO._encode(toy, 4, proc, [led, r, g, b]))

    @staticmethod
    def play_audio_file(toy, sound, playback_mode: AudioPlaybackModes, proc=None):
        toy._execute(IO._encode(toy, 7, proc, [*to_bytes(sound, 2), playback_mode]))

    @staticmethod
    def set_audio_volume(toy, volume, proc=None):
        toy._execute(IO._encode(toy, 8, proc, [volume]))

    @staticmethod
    def get_audio_volume(toy, proc=None):
        return toy._execute(IO._encode(toy, 9, proc)).data[0]

    @staticmethod
    def stop_all_audio(toy, proc=None):
        toy._execute(IO._encode(toy, 10, proc))

    @staticmethod
    def set_all_leds_with_16_bit_mask(toy, mask, values, proc=None):
        toy._execute(IO._encode(toy, 14, proc, [*to_bytes(mask, 2), *values]))

    @staticmethod
    def start_idle_led_animation(toy, proc=None):
        toy._execute(IO._encode(toy, 25, proc))

    @staticmethod
    def set_all_leds_with_32_bit_mask(toy, mask, values, proc=None):
        toy._execute(IO._encode(toy, 26, proc, [*to_bytes(mask, 4), *values]))

    @staticmethod
    def set_all_leds_with_8_bit_mask(toy, mask, values, proc=None):  # Untested / Unknown Param Names
        toy._execute(IO._encode(toy, 28, proc, [*to_bytes(mask, 1), *values]))

    @staticmethod
    def enable_color_tap_notify(toy, enable: bool, proc=None):
        toy._execute(IO._encode(toy, 29, proc, [int(enable)]))

    color_tap_notify = (26, 30, 0xff), lambda listener, p: listener(p.data[0])  # Untested / Unknown Param Names

    @staticmethod
    def set_compressed_frame_player_pixel(toy, x, y, r, g, b, proc=None):
        toy._execute(IO._encode(toy, 45, proc, [x, y, r, g, b]))

    @staticmethod
    def set_compressed_frame_player(toy, frame_data, proc=None):
        toy._execute(IO._encode(toy, 46, proc, [*frame_data]))

    @staticmethod
    def set_compressed_frame_player_one_color(toy, r, g, b, proc=None):
        toy._execute(IO._encode(toy, 47, proc, [r, g, b]))

    @staticmethod
    def save_compressed_frame_player64_bit_frame(toy, frame_index, compressed_frame, proc=None):
        """Stores one 8x8 frame. ``compressed_frame`` is 32 bytes: 4 bit-planes (palette index bit 0..3) of 8 rows,
        bottom row first, most significant bit = leftmost pixel."""
        if len(compressed_frame) != 32:
            raise ValueError('compressed_frame must be 32 bytes (4 bit-planes x 8 rows)')
        toy._execute(IO._encode(toy, 48, proc, [*to_bytes(frame_index, 2), *compressed_frame]))

    @staticmethod
    def save_compressed_frame_player_animation(toy, animation_id, fps: int, fade_animation: bool, palette_colors,
                                               frames_indexes, proc=None):
        """``palette_colors`` is a flat ``[r, g, b, r, g, b, ...]`` list of up to 16 colors."""
        toy._execute(IO._encode(
            toy, 49, proc, [animation_id, bound_value(1, fps, 30), int(fade_animation), len(palette_colors) // 3,
                            *palette_colors,
                            *struct.pack('>%dH' % (len(frames_indexes) + 1), len(frames_indexes), *frames_indexes)]))

    @staticmethod
    def play_compressed_frame_player_animation(toy, animation_id, proc=None):
        toy._execute(IO._encode(toy, 50, proc, [animation_id]))

    @staticmethod
    def play_compressed_frame_player_frame(toy, frame_index, proc=None):
        toy._execute(IO._encode(toy, 51, proc, to_bytes(frame_index, 2)))

    @staticmethod
    def get_compressed_frame_player_list_of_frames(toy, proc=None):
        data = toy._execute(IO._encode(toy, 52, proc)).data
        return struct.unpack('>%dH' % (len(data) // 2), data)

    @staticmethod
    def delete_all_compressed_frame_player_animations_and_frames(toy, proc=None):
        toy._execute(IO._encode(toy, 53, proc))

    @staticmethod
    def pause_compressed_frame_player_animation(toy, proc=None):
        toy._execute(IO._encode(toy, 54, proc))

    @staticmethod
    def resume_compressed_frame_player_animation(toy, proc=None):
        toy._execute(IO._encode(toy, 55, proc))

    @staticmethod
    def reset_compressed_frame_player_animation(toy, proc=None):
        toy._execute(IO._encode(toy, 56, proc))

    @staticmethod
    def override_compressed_frame_player_animation_global_settings(toy, fps: int, fade_options: FadeOverrideOptions,
                                                                   proc=None):
        """``fps`` 0 keeps each animation's own frame rate."""
        toy._execute(IO._encode(toy, 57, proc, [bound_value(0, fps, 30), fade_options]))

    @staticmethod
    def set_compressed_frame_player_frame_rotation(toy, rotation: FrameRotationOptions, proc=None):
        toy._execute(IO._encode(toy, 58, proc, [int(rotation)]))

    @staticmethod
    def set_compressed_frame_player_text_scrolling(toy, text: str, r, g, b, speed: int, repeat: bool, proc=None):
        """Scrolls up to 25 characters across the matrix. ``speed`` is frames per second, 1-30."""
        toy._execute(IO._encode(toy, 59, proc, [r, g, b, bound_value(1, speed, 30), int(repeat),
                                                *to_text_bytes(text)[:25], 0]))

    set_compressed_frame_player_text_scrolling_notify = (26, 60, 0xff), lambda listener, p: listener(
        TextScrollingReasonCodes(p.data[0]))

    @staticmethod
    def draw_compressed_frame_player_line(toy, x1, y1, x2, y2, r, g, b, proc=None):
        toy._execute(IO._encode(toy, 61, proc, [x1, y1, x2, y2, r, g, b]))

    @staticmethod
    def draw_compressed_frame_player_fill(toy, x1, y1, x2, y2, r, g, b, proc=None):
        toy._execute(IO._encode(toy, 62, proc, [x1, y1, x2, y2, r, g, b]))

    compressed_frame_player_animation_complete_notify = (26, 63, 0xff), lambda listener, p: listener(p.data[0])

    @staticmethod
    def assign_compressed_frame_player_frames_to_animation(toy, animation_id, frames_indexes, proc=None):
        toy._execute(IO._encode(toy, 64, proc, [
            animation_id, *struct.pack('>%dH' % (len(frames_indexes) + 1), len(frames_indexes), *frames_indexes)]))

    @staticmethod
    def save_compressed_frame_player_animation_without_frames(toy, animation_id, fps: int, fade_animation: bool,
                                                              palette_colors, frame_count: int, proc=None):
        toy._execute(IO._encode(toy, 65, proc, [animation_id, bound_value(1, fps, 30), int(fade_animation),
                                                len(palette_colors) // 3, *palette_colors, *to_bytes(frame_count, 2)]))

    @staticmethod
    def set_compressed_frame_player_single_character(toy, r: int, g: int, b: int, character, proc=None):
        toy._execute(IO._encode(toy, 66, proc, [r, g, b, ord(character) if isinstance(character, str) else character]))

    @staticmethod
    def play_compressed_frame_player_animation_with_loop_option(toy, animation_id, loop, proc=None):
        toy._execute(IO._encode(toy, 67, proc, [animation_id, int(loop)]))

    @staticmethod
    def get_active_color_palette(toy, proc=None):
        return toy._execute(IO._encode(toy, 68, proc)).data

    @staticmethod
    def set_active_color_palette(toy, rgb_index_bytes, proc=None):
        toy._execute(IO._encode(toy, 69, proc, rgb_index_bytes))

    @staticmethod
    def get_color_identification_report(toy, red, green, blue, confidence_threshold, proc=None):
        return toy._execute(IO._encode(toy, 70, proc, [red, green, blue, confidence_threshold])).data

    @staticmethod
    def load_color_palette(toy, palette_index, proc=None):
        toy._execute(IO._encode(toy, 71, proc, [palette_index]))

    @staticmethod
    def save_color_palette(toy, palette_index, proc=None):
        toy._execute(IO._encode(toy, 72, proc, [palette_index]))

    @staticmethod
    def get_compressed_frame_player_frame_info_type(toy, proc=None):
        return FrameInfoTypes(toy._execute(IO._encode(toy, 76, proc)).data[0])

    @staticmethod
    def save_compressed_frame_player16_bit_frame(toy, frame_index, plane0, plane1, plane2, plane3, proc=None):
        """Returns the index the frame was saved at."""
        return to_int(toy._execute(IO._encode(
            toy, 77, proc, struct.pack('>5H', frame_index, plane0, plane1, plane2, plane3))).data)

    @staticmethod
    def release_led_requests(toy, proc=None):
        toy._execute(IO._encode(toy, 78, proc))
