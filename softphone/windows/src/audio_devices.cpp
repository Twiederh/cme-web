// audio_devices.cpp – Audiogeräte (WASAPI) mit Anzeigenamen. Die ID ist dieselbe, die baresips Modul „wasapi“
// erwartet (IMMDevice::GetId).
#include "app.h"
#include <initguid.h>
#include <mmdeviceapi.h>
#include <functiondiscoverykeys_devpkey.h>

struct AudioDevice {
	std::string id, name;
};

std::vector<AudioDevice> ListAudioDevices(bool capture)
{
	std::vector<AudioDevice> r;
	IMMDeviceEnumerator *en = nullptr;
	if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, __uuidof(IMMDeviceEnumerator), (void **)&en)))
		return r;
	IMMDeviceCollection *col = nullptr;
	if (SUCCEEDED(en->EnumAudioEndpoints(capture ? eCapture : eRender, DEVICE_STATE_ACTIVE, &col))) {
		UINT n = 0;
		col->GetCount(&n);
		for (UINT i = 0; i < n; i++) {
			IMMDevice *d = nullptr;
			if (FAILED(col->Item(i, &d)))
				continue;
			LPWSTR id = nullptr;
			IPropertyStore *ps = nullptr;
			AudioDevice a;
			if (SUCCEEDED(d->GetId(&id))) {
				a.id = U(id);
				CoTaskMemFree(id);
			}
			if (SUCCEEDED(d->OpenPropertyStore(STGM_READ, &ps))) {
				PROPVARIANT v;
				PropVariantInit(&v);
				if (SUCCEEDED(ps->GetValue(PKEY_Device_FriendlyName, &v)) && v.vt == VT_LPWSTR)
					a.name = U(v.pwszVal);
				PropVariantClear(&v);
				ps->Release();
			}
			d->Release();
			if (!a.id.empty())
				r.push_back(a.name.empty() ? AudioDevice{ a.id, a.id } : a);
		}
		col->Release();
	}
	en->Release();
	return r;
}
