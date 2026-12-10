/*
 * cmevideo_stub.c – Video-Teil der C-Schicht für Plattformen ohne cmevideo.m (Windows).
 * Die Windows-App telefoniert vorerst nur mit Ton: keine Kamera, keine Anzeige, keine Bildschirmfreigabe.
 */
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include "cmesip.h"

#ifndef ENOTSUP
#define ENOTSUP 129
#endif

int cmevideo_init(void) { return 0; }
void cmevideo_close(void) {}

void cmesip_set_video_handler(cmesip_video_h *h, void *arg) { (void)h; (void)arg; }

int cmesip_video_devices(char *buf, size_t size)
{
	if (!buf || !size)
		return EINVAL;
	buf[0] = '\0';
	return 0;
}

void cmesip_screen_filter(void *filter) { (void)filter; }
int cmesip_screen_update(void *filter) { (void)filter; return ENOTSUP; }
