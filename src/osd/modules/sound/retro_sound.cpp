//============================================================
//
//  retro_sound.c - libretro implementation of MAME sound routines
//
//  Copyright (c) 1996-2010, Nicola Salmoria and the MAME Team.
//  Visit http://mamedev.org for licensing and usage restrictions.
//
//  SDLMAME by Olivier Galibert and R. Belmont
//
//============================================================

#include "sound_module.h"
#include "modules/osdmodule.h"

#include <cstdint>
#include <vector>

// MAME headers
#include "emu.h"
#include "emuopts.h"

#include "libretro-internal/libretro.h"

#define INT16 int16_t

extern int retro_pause;
extern retro_audio_sample_batch_t audio_batch_cb;

namespace {

// Buffer stereo int16_t frames inside MAME's sound_manager::update() and flush
// via audio_batch_cb() at the top level of retro_run(), outside all
// ASYNCIFY_REMOVE-excluded frames so synchronous OpenAL al_write() ->
// retro_sleep(1) -> _emscripten_sleep(1) never unwinds through excluded code.
std::vector<int16_t> s_pending_audio;

} // namespace

void retrom_queue_audio(const int16_t *buffer, int samples_this_frame)
{
	if (retro_pause == -1 || !buffer || samples_this_frame <= 0)
		return;
	constexpr size_t kMaxBufferedFrames = 16384;
	const size_t current_frames = s_pending_audio.size() / 2;
	if (current_frames + static_cast<size_t>(samples_this_frame) > kMaxBufferedFrames)
		s_pending_audio.clear();
	s_pending_audio.insert(s_pending_audio.end(), buffer, buffer + static_cast<size_t>(samples_this_frame) * 2);
}

void retrom_flush_audio()
{
	if (s_pending_audio.empty())
		return;
	const size_t frames = s_pending_audio.size() / 2;
	if (retro_pause != -1 && audio_batch_cb)
		audio_batch_cb(s_pending_audio.data(), frames);
	s_pending_audio.clear();
}

void retrom_clear_audio()
{
	s_pending_audio.clear();
}

//============================================================
//  DEBUGGING
//============================================================

#define LOG_SOUND       0

//  CLASS
//============================================================

class sound_retro : public osd_module, public sound_module
{
public:
	sound_retro()
	: osd_module(OSD_SOUND_PROVIDER, "retro"), sound_module()
	{
	}
	virtual ~sound_retro() { }

	virtual int init(const osd_options &options) { retrom_clear_audio(); return 0; }
	virtual void exit() { retrom_clear_audio(); }

	// sound_module

	virtual void update_audio_stream(bool is_throttled, const INT16 *buffer, int samples_this_frame) {
	    retrom_queue_audio(buffer, samples_this_frame);
	}

	virtual void set_mastervolume(int attenuation) {}
};


MODULE_DEFINITION(SOUND_RETRO, sound_retro)
