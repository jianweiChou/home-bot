// Native macOS CoreAudio helper: list output devices or switch default output device.
// Usage:
//   homebot-audio-dev --list
//   homebot-audio-dev --set <uid_or_name>
#include <CoreAudio/CoreAudio.h>
#include <CoreFoundation/CoreFoundation.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void cfstr_to_utf8(CFStringRef s, char *buf, size_t n) {
    if (!s || !CFStringGetCString(s, buf, (CFIndex)n, kCFStringEncodingUTF8)) {
        buf[0] = '\0';
    }
}

static void print_json_escaped(const char *s) {
    putchar('"');
    for (; *s; s++) {
        unsigned char c = (unsigned char)*s;
        if (c == '"' || c == '\\') {
            printf("\\%c", c);
        } else if (c == '\n') {
            fputs("\\n", stdout);
        } else if (c == '\r') {
            fputs("\\r", stdout);
        } else if (c == '\t') {
            fputs("\\t", stdout);
        } else if (c < 0x20) {
            printf("\\u%04x", c);
        } else {
            putchar(c);
        }
    }
    putchar('"');
}

static int ci_eq(const char *a, const char *b) {
    while (*a && *b) {
        if (tolower((unsigned char)*a) != tolower((unsigned char)*b)) return 0;
        a++;
        b++;
    }
    return *a == *b;
}

static int ci_contains(const char *hay, const char *needle) {
    size_t nlen = strlen(needle);
    if (nlen == 0) return 1;
    for (; *hay; hay++) {
        size_t i = 0;
        while (i < nlen && hay[i] && tolower((unsigned char)hay[i]) == tolower((unsigned char)needle[i])) {
            i++;
        }
        if (i == nlen) return 1;
    }
    return 0;
}

static AudioDeviceID get_default_output(void) {
    AudioDeviceID dev = kAudioObjectUnknown;
    UInt32 sz = sizeof(dev);
    AudioObjectPropertyAddress addr = {
        kAudioHardwarePropertyDefaultOutputDevice,
        kAudioObjectPropertyScopeGlobal,
        kAudioObjectPropertyElementMain
    };
    AudioObjectGetPropertyData(kAudioObjectSystemObject, &addr, 0, NULL, &sz, &dev);
    return dev;
}

static int output_channels(AudioDeviceID dev) {
    AudioObjectPropertyAddress addr = {
        kAudioDevicePropertyStreamConfiguration,
        kAudioObjectPropertyScopeOutput,
        kAudioObjectPropertyElementMain
    };
    UInt32 sz = 0;
    if (AudioObjectGetPropertyDataSize(dev, &addr, 0, NULL, &sz) != noErr || sz < sizeof(AudioBufferList)) {
        return 0;
    }
    AudioBufferList *list = (AudioBufferList *)malloc(sz);
    if (!list) return 0;
    int ch = 0;
    if (AudioObjectGetPropertyData(dev, &addr, 0, NULL, &sz, list) == noErr) {
        for (UInt32 i = 0; i < list->mNumberBuffers; i++) {
            ch += (int)list->mBuffers[i].mNumberChannels;
        }
    }
    free(list);
    return ch;
}

static void read_str_prop(AudioDeviceID dev, AudioObjectPropertySelector sel, char *buf, size_t n) {
    CFStringRef ref = NULL;
    UInt32 sz = sizeof(ref);
    AudioObjectPropertyAddress addr = {
        sel,
        kAudioObjectPropertyScopeGlobal,
        kAudioObjectPropertyElementMain
    };
    if (AudioObjectGetPropertyData(dev, &addr, 0, NULL, &sz, &ref) == noErr && ref) {
        cfstr_to_utf8(ref, buf, n);
        CFRelease(ref);
    } else {
        buf[0] = '\0';
    }
}

static int is_virtual_name(const char *name) {
    return ci_contains(name, "blackhole") || ci_contains(name, "loopback") || ci_contains(name, "soundflower");
}

typedef struct {
    AudioDeviceID id;
    int channels;
    int is_default;
    int is_virtual;
    char name[256];
    char uid[256];
} OutDev;

static int load_outputs(OutDev **out_list) {
    AudioDeviceID def = get_default_output();
    AudioObjectPropertyAddress addr = {
        kAudioHardwarePropertyDevices,
        kAudioObjectPropertyScopeGlobal,
        kAudioObjectPropertyElementMain
    };
    UInt32 sz = 0;
    if (AudioObjectGetPropertyDataSize(kAudioObjectSystemObject, &addr, 0, NULL, &sz) != noErr || sz == 0) {
        *out_list = NULL;
        return 0;
    }
    int total = (int)(sz / sizeof(AudioDeviceID));
    AudioDeviceID *ids = (AudioDeviceID *)malloc(sz);
    OutDev *list = (OutDev *)calloc((size_t)total, sizeof(OutDev));
    if (!ids || !list) {
        free(ids);
        free(list);
        *out_list = NULL;
        return 0;
    }
    if (AudioObjectGetPropertyData(kAudioObjectSystemObject, &addr, 0, NULL, &sz, ids) != noErr) {
        free(ids);
        free(list);
        *out_list = NULL;
        return 0;
    }
    int n = 0;
    for (int i = 0; i < total; i++) {
        int ch = output_channels(ids[i]);
        if (ch <= 0) continue;
        OutDev *d = &list[n++];
        d->id = ids[i];
        d->channels = ch;
        d->is_default = (ids[i] == def) ? 1 : 0;
        read_str_prop(ids[i], kAudioObjectPropertyName, d->name, sizeof(d->name));
        read_str_prop(ids[i], kAudioDevicePropertyDeviceUID, d->uid, sizeof(d->uid));
        d->is_virtual = is_virtual_name(d->name);
    }
    free(ids);
    *out_list = list;
    return n;
}

static void print_dev_json(const OutDev *d) {
    fputs("{\"uid\":", stdout);
    print_json_escaped(d->uid);
    fputs(",\"name\":", stdout);
    print_json_escaped(d->name);
    printf(",\"channels\":%d,\"default\":%s,\"virtual\":%s}",
           d->channels,
           d->is_default ? "true" : "false",
           d->is_virtual ? "true" : "false");
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: %s --list | --set <uid_or_name>\n", argv[0]);
        return 2;
    }
    OutDev *list = NULL;
    int count = load_outputs(&list);
    if (strcmp(argv[1], "--list") == 0) {
        putchar('[');
        for (int i = 0; i < count; i++) {
            if (i > 0) putchar(',');
            print_dev_json(&list[i]);
        }
        puts("]");
        free(list);
        return 0;
    }
    if (strcmp(argv[1], "--set") == 0 && argc >= 3) {
        const char *target = argv[2];
        int match = -1;
        for (int i = 0; i < count; i++) {
            if (strcmp(list[i].uid, target) == 0 || ci_eq(list[i].name, target)) {
                match = i;
                break;
            }
        }
        if (match < 0) {
            for (int i = 0; i < count; i++) {
                if (ci_contains(list[i].name, target)) {
                    match = i;
                    break;
                }
            }
        }
        if (match < 0) {
            fprintf(stderr, "device not found: %s\n", target);
            free(list);
            return 3;
        }
        AudioDeviceID chosen = list[match].id;
        AudioObjectPropertyAddress addr = {
            kAudioHardwarePropertyDefaultOutputDevice,
            kAudioObjectPropertyScopeGlobal,
            kAudioObjectPropertyElementMain
        };
        OSStatus st = AudioObjectSetPropertyData(kAudioObjectSystemObject, &addr, 0, NULL, sizeof(chosen), &chosen);
        if (st != noErr) {
            fprintf(stderr, "AudioObjectSetPropertyData failed: %d\n", (int)st);
            free(list);
            return 4;
        }
        list[match].is_default = 1;
        print_dev_json(&list[match]);
        putchar('\n');
        free(list);
        return 0;
    }
    free(list);
    fprintf(stderr, "unknown option\n");
    return 2;
}
