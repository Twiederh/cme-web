// json.cpp – siehe json.h
#include "json.h"
#include <cstdlib>
#include <cstdio>

static const Json kEmpty;

const Json &Json::operator[](const std::string &key) const
{
	if (type != Object)
		return kEmpty;
	auto it = obj.find(key);
	return it == obj.end() ? kEmpty : it->second;
}

const Json &Json::operator[](size_t i) const
{
	return type == Array && i < arr.size() ? arr[i] : kEmpty;
}

std::string Json::s(const std::string &def) const
{
	switch (type) {
	case String: return str;
	case Number: {
		char buf[64];
		if (num == (long long)num)
			snprintf(buf, sizeof(buf), "%lld", (long long)num);
		else
			snprintf(buf, sizeof(buf), "%g", num);
		return buf;
	}
	case Bool: return b ? "true" : "false";
	default: return def;
	}
}

long long Json::i(long long def) const
{
	if (type == Number)
		return (long long)num;
	if (type == String && !str.empty())
		return atoll(str.c_str());
	return def;
}

bool Json::truthy() const
{
	switch (type) {
	case Bool: return b;
	case Number: return num != 0;
	case String: return !str.empty() && str != "0" && str != "false";
	case Array: return !arr.empty();
	case Object: return !obj.empty();
	default: return false;
	}
}

namespace {

struct Parser {
	const std::string &t;
	size_t p = 0;
	std::string err;

	explicit Parser(const std::string &text) : t(text) {}

	void ws() { while (p < t.size() && (t[p] == ' ' || t[p] == '\t' || t[p] == '\n' || t[p] == '\r')) p++; }
	bool fail(const char *m) { if (err.empty()) err = std::string(m) + " bei Zeichen " + std::to_string(p); return false; }

	static void utf8(std::string &o, unsigned cp)
	{
		if (cp < 0x80) o += (char)cp;
		else if (cp < 0x800) { o += (char)(0xC0 | (cp >> 6)); o += (char)(0x80 | (cp & 0x3F)); }
		else if (cp < 0x10000) { o += (char)(0xE0 | (cp >> 12)); o += (char)(0x80 | ((cp >> 6) & 0x3F)); o += (char)(0x80 | (cp & 0x3F)); }
		else { o += (char)(0xF0 | (cp >> 18)); o += (char)(0x80 | ((cp >> 12) & 0x3F)); o += (char)(0x80 | ((cp >> 6) & 0x3F)); o += (char)(0x80 | (cp & 0x3F)); }
	}

	bool hex4(unsigned &v)
	{
		if (p + 4 > t.size()) return fail("\\u unvollständig");
		v = 0;
		for (int k = 0; k < 4; k++) {
			char c = t[p++];
			v <<= 4;
			if (c >= '0' && c <= '9') v |= c - '0';
			else if (c >= 'a' && c <= 'f') v |= c - 'a' + 10;
			else if (c >= 'A' && c <= 'F') v |= c - 'A' + 10;
			else return fail("\\u ungültig");
		}
		return true;
	}

	bool string(std::string &o)
	{
		if (t[p] != '"') return fail("\" erwartet");
		p++;
		while (p < t.size()) {
			char c = t[p++];
			if (c == '"') return true;
			if (c != '\\') { o += c; continue; }
			if (p >= t.size()) break;
			char e = t[p++];
			switch (e) {
			case '"': o += '"'; break;
			case '\\': o += '\\'; break;
			case '/': o += '/'; break;
			case 'b': o += '\b'; break;
			case 'f': o += '\f'; break;
			case 'n': o += '\n'; break;
			case 'r': o += '\r'; break;
			case 't': o += '\t'; break;
			case 'u': {
				unsigned cp;
				if (!hex4(cp)) return false;
				if (cp >= 0xD800 && cp < 0xDC00 && p + 6 <= t.size() && t[p] == '\\' && t[p + 1] == 'u') {
					p += 2;
					unsigned lo;
					if (!hex4(lo)) return false;
					cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
				}
				utf8(o, cp);
				break;
			}
			default: return fail("Escape ungültig");
			}
		}
		return fail("String nicht beendet");
	}

	bool value(Json &v, int depth)
	{
		if (depth > 64) return fail("zu tief verschachtelt");
		ws();
		if (p >= t.size()) return fail("Wert erwartet");
		char c = t[p];
		if (c == '{') {
			v.type = Json::Object;
			p++;
			ws();
			if (p < t.size() && t[p] == '}') { p++; return true; }
			for (;;) {
				ws();
				std::string k;
				if (p >= t.size() || !string(k)) return fail("Schlüssel erwartet");
				ws();
				if (p >= t.size() || t[p] != ':') return fail(": erwartet");
				p++;
				Json child;
				if (!value(child, depth + 1)) return false;
				v.obj[k] = std::move(child);
				ws();
				if (p < t.size() && t[p] == ',') { p++; continue; }
				if (p < t.size() && t[p] == '}') { p++; return true; }
				return fail(", oder } erwartet");
			}
		}
		if (c == '[') {
			v.type = Json::Array;
			p++;
			ws();
			if (p < t.size() && t[p] == ']') { p++; return true; }
			for (;;) {
				Json child;
				if (!value(child, depth + 1)) return false;
				v.arr.push_back(std::move(child));
				ws();
				if (p < t.size() && t[p] == ',') { p++; continue; }
				if (p < t.size() && t[p] == ']') { p++; return true; }
				return fail(", oder ] erwartet");
			}
		}
		if (c == '"') {
			v.type = Json::String;
			return string(v.str);
		}
		if (t.compare(p, 4, "true") == 0) { v.type = Json::Bool; v.b = true; p += 4; return true; }
		if (t.compare(p, 5, "false") == 0) { v.type = Json::Bool; v.b = false; p += 5; return true; }
		if (t.compare(p, 4, "null") == 0) { v.type = Json::Null; p += 4; return true; }
		if (c == '-' || (c >= '0' && c <= '9')) {
			const char *s = t.c_str() + p;
			char *end = nullptr;
			v.type = Json::Number;
			v.num = strtod(s, &end);
			if (end == s) return fail("Zahl ungültig");
			p += (size_t)(end - s);
			return true;
		}
		return fail("unerwartetes Zeichen");
	}
};

} // namespace

bool Json::parse(const std::string &text, Json &out, std::string *err)
{
	Parser ps(text);
	out = Json();
	bool ok = ps.value(out, 0);
	if (ok) {
		ps.ws();
		if (ps.p != text.size())
			ok = ps.fail("Text nach dem Ende");
	}
	if (!ok && err)
		*err = ps.err;
	return ok;
}

std::string JsonEscape(const std::string &s)
{
	std::string o = "\"";
	for (unsigned char c : s) {
		switch (c) {
		case '"': o += "\\\""; break;
		case '\\': o += "\\\\"; break;
		case '\n': o += "\\n"; break;
		case '\r': o += "\\r"; break;
		case '\t': o += "\\t"; break;
		default:
			if (c < 0x20) {
				char b[8];
				snprintf(b, sizeof(b), "\\u%04x", c);
				o += b;
			} else {
				o += (char)c;
			}
		}
	}
	return o + "\"";
}

std::string JsonObject(const std::vector<std::pair<std::string, std::string>> &strings,
                       const std::vector<std::pair<std::string, bool>> &bools)
{
	std::string o = "{";
	bool first = true;
	for (auto &kv : strings) {
		if (!first) o += ",";
		first = false;
		o += JsonEscape(kv.first) + ":" + JsonEscape(kv.second);
	}
	for (auto &kv : bools) {
		if (!first) o += ",";
		first = false;
		o += JsonEscape(kv.first) + ":" + (kv.second ? "true" : "false");
	}
	return o + "}";
}
