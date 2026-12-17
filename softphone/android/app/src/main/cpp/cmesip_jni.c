/*
 * cmesip_jni.c – JNI-Brücke von der Java-/Kotlin-Schicht der Android-App zur C-Schnittstelle cmesip.
 *
 * Eine Instanz pro Prozess (cmesip ist global). Die Ereignisse kommen aus dem baresip-Thread:
 * dort wird der Thread an die JVM angehängt und der Java-Listener aufgerufen. Der Listener muss
 * deshalb schnell zurückkehren (in der App auf den Hauptthread weiterreichen).
 */
#include <jni.h>
#include <stdbool.h>
#include <string.h>
#include <stdlib.h>
#include <android/log.h>

#include "cmesip.h"

#define TAG "cmesip_jni"
#define CLS "de/wiederhol/cmephone/sip/CmeSipNative"

static JavaVM *g_vm;
static jobject g_listener;          /* globale Referenz auf den Listener */
static jmethodID g_on_event;        /* void onEvent(int, String, String, String) */

/* ---------- Hilfen ---------- */

static const char *jstr(JNIEnv *env, jstring s, char **tmp)
{
	*tmp = NULL;
	if (!s)
		return NULL;
	const char *c = (*env)->GetStringUTFChars(env, s, NULL);
	return c;
}

static void jstr_done(JNIEnv *env, jstring s, const char *c)
{
	if (s && c)
		(*env)->ReleaseStringUTFChars(env, s, c);
}

static jstring to_jstring(JNIEnv *env, const char *s)
{
	return s ? (*env)->NewStringUTF(env, s) : NULL;
}

/* Ereignisse aus dem baresip-Thread an Java weiterreichen */
static void event_cb(int ev, const char *call_id, const char *peer, const char *text, void *arg)
{
	(void)arg;
	JNIEnv *env = NULL;
	bool attached = false;

	if (!g_vm || !g_listener || !g_on_event)
		return;

	jint r = (*g_vm)->GetEnv(g_vm, (void **)&env, JNI_VERSION_1_6);
	if (r == JNI_EDETACHED) {
		if ((*g_vm)->AttachCurrentThread(g_vm, &env, NULL) != JNI_OK)
			return;
		attached = true;
	} else if (r != JNI_OK) {
		return;
	}

	jstring jcall = to_jstring(env, call_id);
	jstring jpeer = to_jstring(env, peer);
	jstring jtext = to_jstring(env, text);
	(*env)->CallVoidMethod(env, g_listener, g_on_event, (jint)ev, jcall, jpeer, jtext);
	if ((*env)->ExceptionCheck(env)) {
		(*env)->ExceptionClear(env);
		__android_log_print(ANDROID_LOG_WARN, TAG, "Java-Listener hat eine Ausnahme ausgelöst");
	}
	if (jcall) (*env)->DeleteLocalRef(env, jcall);
	if (jpeer) (*env)->DeleteLocalRef(env, jpeer);
	if (jtext) (*env)->DeleteLocalRef(env, jtext);

	if (attached)
		(*g_vm)->DetachCurrentThread(g_vm);
}

/* ---------- Laden ---------- */

JNIEXPORT jint JNI_OnLoad(JavaVM *vm, void *reserved)
{
	(void)reserved;
	g_vm = vm;
	return JNI_VERSION_1_6;
}

/* ---------- Start / Stop ---------- */

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeStart(JNIEnv *env, jclass cls, jstring software,
	jstring config, jstring modules, jobject listener)
{
	if (g_listener) {
		(*env)->DeleteGlobalRef(env, g_listener);
		g_listener = NULL;
	}
	if (listener) {
		g_listener = (*env)->NewGlobalRef(env, listener);
		jclass lc = (*env)->GetObjectClass(env, listener);
		g_on_event = (*env)->GetMethodID(env, lc, "onEvent",
			"(ILjava/lang/String;Ljava/lang/String;Ljava/lang/String;)V");
		(*env)->DeleteLocalRef(env, lc);
		if (!g_on_event)
			return -1;
	}

	char *t;
	const char *sw = jstr(env, software, &t);
	const char *cf = jstr(env, config, &t);
	const char *md = jstr(env, modules, &t);
	int err = cmesip_start(sw, cf, md, listener ? event_cb : NULL, NULL);
	jstr_done(env, software, sw);
	jstr_done(env, config, cf);
	jstr_done(env, modules, md);
	return err;
}

JNIEXPORT void JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeStop(JNIEnv *env, jclass cls)
{
	(void)cls;
	cmesip_stop();
	if (g_listener) {
		(*env)->DeleteGlobalRef(env, g_listener);
		g_listener = NULL;
	}
}

JNIEXPORT jboolean JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeRunning(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return cmesip_running() ? JNI_TRUE : JNI_FALSE;
}

/* ---------- Konto ---------- */

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeSetAccount(JNIEnv *env, jclass cls, jstring aor,
	jstring uriParams, jstring hdrParams, jstring regHdr)
{
	(void)cls;
	char *t;
	const char *a = jstr(env, aor, &t);
	const char *u = jstr(env, uriParams, &t);
	const char *h = jstr(env, hdrParams, &t);
	const char *r = jstr(env, regHdr, &t);
	int err = cmesip_set_account(a, u, h, r);
	jstr_done(env, aor, a);
	jstr_done(env, uriParams, u);
	jstr_done(env, hdrParams, h);
	jstr_done(env, regHdr, r);
	return err;
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeRegister(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return cmesip_register();
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeUnregister(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return cmesip_unregister();
}

JNIEXPORT void JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeRemoveAccount(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	cmesip_remove_account();
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeNetworkChanged(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return cmesip_network_changed();
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeSetInstance(JNIEnv *env, jclass cls, jstring uuid)
{
	(void)cls;
	char *t;
	const char *u = jstr(env, uuid, &t);
	int err = cmesip_set_instance(u);
	jstr_done(env, uuid, u);
	return err;
}

/* ---------- Anrufe ---------- */

/* Gibt die neue Call-ID zurück oder null (Fehler wird als negative Zahl im Log gemeldet) */
JNIEXPORT jstring JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeDial(JNIEnv *env, jclass cls, jstring uri,
	jstring fromUri, jstring replaces, jboolean video)
{
	(void)cls;
	char *t;
	char buf[256] = {0};
	const char *u = jstr(env, uri, &t);
	const char *f = jstr(env, fromUri, &t);
	const char *r = jstr(env, replaces, &t);
	int err = cmesip_dial(u, f, r, video == JNI_TRUE, buf, sizeof(buf));
	jstr_done(env, uri, u);
	jstr_done(env, fromUri, f);
	jstr_done(env, replaces, r);
	if (err != 0 || !buf[0])
		return NULL;
	return (*env)->NewStringUTF(env, buf);
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeAnswer(JNIEnv *env, jclass cls, jstring callId)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	int err = cmesip_answer(c);
	jstr_done(env, callId, c);
	return err;
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeHangup(JNIEnv *env, jclass cls, jstring callId,
	jint scode)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	int err = cmesip_hangup(c, (unsigned)scode);
	jstr_done(env, callId, c);
	return err;
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeHold(JNIEnv *env, jclass cls, jstring callId,
	jboolean hold, jstring hdrs)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	const char *h = jstr(env, hdrs, &t);
	int err = cmesip_hold(c, hold == JNI_TRUE, h);
	jstr_done(env, callId, c);
	jstr_done(env, hdrs, h);
	return err;
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeMute(JNIEnv *env, jclass cls, jstring callId,
	jboolean mute)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	int err = cmesip_mute(c, mute == JNI_TRUE);
	jstr_done(env, callId, c);
	return err;
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeSendDtmf(JNIEnv *env, jclass cls, jstring callId,
	jchar key)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	int err = cmesip_send_dtmf(c, (char)key);
	jstr_done(env, callId, c);
	return err;
}

JNIEXPORT jstring JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeCallInfo(JNIEnv *env, jclass cls, jstring callId)
{
	(void)cls;
	char *t;
	char buf[256] = {0};
	const char *c = jstr(env, callId, &t);
	int err = cmesip_call_info(c, buf, sizeof(buf));
	jstr_done(env, callId, c);
	return err == 0 ? (*env)->NewStringUTF(env, buf) : NULL;
}

JNIEXPORT jstring JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeCallTags(JNIEnv *env, jclass cls, jstring callId)
{
	(void)cls;
	char *t;
	char buf[256] = {0};
	const char *c = jstr(env, callId, &t);
	int err = cmesip_call_tags(c, buf, sizeof(buf));
	jstr_done(env, callId, c);
	return err == 0 ? (*env)->NewStringUTF(env, buf) : NULL;
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeCallCount(JNIEnv *env, jclass cls)
{
	(void)env; (void)cls;
	return cmesip_call_count();
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeRedirect(JNIEnv *env, jclass cls, jstring callId,
	jstring uri)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	const char *u = jstr(env, uri, &t);
	int err = cmesip_redirect(c, u);
	jstr_done(env, callId, c);
	jstr_done(env, uri, u);
	return err;
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeTransfer(JNIEnv *env, jclass cls, jstring callId,
	jstring uri)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	const char *u = jstr(env, uri, &t);
	int err = cmesip_transfer(c, u);
	jstr_done(env, callId, c);
	jstr_done(env, uri, u);
	return err;
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeRecord(JNIEnv *env, jclass cls, jstring callId,
	jstring path)
{
	(void)cls;
	char *t;
	const char *c = jstr(env, callId, &t);
	const char *p = jstr(env, path, &t);
	int err = cmesip_record(c, p);
	jstr_done(env, callId, c);
	jstr_done(env, path, p);
	return err;
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeAudioSession(JNIEnv *env, jclass cls, jboolean active)
{
	(void)env; (void)cls;
	return cmesip_audio_session(active == JNI_TRUE);
}

/* ---------- Abos / Log ---------- */

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeSubscribe(JNIEnv *env, jclass cls, jstring uri,
	jstring event, jstring fromUri, jint expires, jstring hdrs)
{
	(void)cls;
	char *t;
	const char *u = jstr(env, uri, &t);
	const char *e = jstr(env, event, &t);
	const char *f = jstr(env, fromUri, &t);
	const char *h = jstr(env, hdrs, &t);
	int err = cmesip_subscribe(u, e, f, (unsigned)expires, h);
	jstr_done(env, uri, u);
	jstr_done(env, event, e);
	jstr_done(env, fromUri, f);
	jstr_done(env, hdrs, h);
	return err;
}

JNIEXPORT void JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeUnsubscribe(JNIEnv *env, jclass cls, jint id)
{
	(void)env; (void)cls;
	cmesip_unsubscribe(id);
}

JNIEXPORT jint JNICALL
Java_de_wiederhol_cmephone_sip_CmeSipNative_nativeSetTrace(JNIEnv *env, jclass cls, jboolean on)
{
	(void)env; (void)cls;
	return cmesip_set_trace(on == JNI_TRUE);
}
