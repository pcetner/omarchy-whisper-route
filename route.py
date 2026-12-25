#!/usr/bin/python3
"""Event-driven Superwhisper policy. Retry fresh failed Cloud dictations locally, without injecting keystrokes."""
import json
import os
from pathlib import Path
import sys
import subprocess
import time
from threading import Thread

from gi.repository import Gio, GLib

CONFIG = Path.home() / '.config/superwhisper'
USAGE = CONFIG / 'cloud-usage.json'
RECORDINGS = Path.home() / '.local/share/superwhisper/recordings'
STATE = Path.home() / '.local/state/pcetner.whisper-route/health.json'
PREFS = STATE.with_name('routing.json')
LANGUAGES = {
    'offline_lite': set('auto en en-GB bg hr cs da nl et fi fr de el hu it lv lt mt pl pt ro sk sl es sv uk'.split()),
    'offline': set('auto en en-GB fr de it es pt el nl pl zh ja ko vi ar'.split()),
}
FALLBACK = 'offline_lite'
MODES = ('cloud', FALLBACK, 'offline')


def preferences(data):
    order = data['order']
    enabled = data['enabled']
    if (type(enabled) is not bool
            or not isinstance(order, list) or not 1 <= len(order) <= 3
            or not all(m in MODES for m in order) or len(set(order)) != len(order)):
        raise ValueError('Invalid routing preferences')
    return dict(enabled=enabled, order=order)


def load_preferences():
    try:
        return preferences(json.loads(PREFS.read_text()))
    except (OSError, ValueError, TypeError, KeyError):
        return dict(enabled=False, order=list(MODES[:2]))


def quota():
    try:
        data = json.loads(USAGE.read_text())
        device = (CONFIG/'cloud-device-id').read_text().strip()
        if not device or data['device'] != device:
            return None
        snapshot = data['snapshot']
        values = tuple(snapshot[k] for k in ('usedWords', 'wordLimit', 'resetsAt'))
        if all(type(v) is int and v >= 0 for v in values) and values[2] > 0:
            return values
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def choose(online, usage, now):
    if not online or usage is None:
        return FALLBACK
    used, limit, reset = usage
    return 'cloud' if limit > 0 and (used < limit or now >= reset) else FALLBACK


def sw(*args):
    return json.loads(subprocess.check_output(['/usr/bin/superwhisper', *args],
                      timeout=10, stderr=subprocess.DEVNULL))


def notify(message):
    try:
        subprocess.run(['/usr/bin/notify-send', '-a', 'Superwhisper', 'Dictation', message],
                       timeout=3, check=False)
    except (OSError, subprocess.TimeoutExpired):
        pass


def active(unit):
    return subprocess.run(['systemctl', '--user', 'is-active', '--quiet', unit],
                          timeout=4, stderr=subprocess.DEVNULL).returncode == 0


def load_health():
    try:
        saved = json.loads(STATE.read_text())
        if (isinstance(saved, dict) and isinstance(saved.get('seen'), str)
                and all(type(saved.get(m)) in (int, float) for m in MODES)):
            return saved
    except (ValueError, OSError):
        pass
    return dict.fromkeys(MODES, 0) | {'seen': ''}


def observe(health, last, now):
    # Remember only a completion identifier and cooldown deadlines.
    created = last.get('createdAt')
    if type(created) not in (int, float) or not 0 <= now-created < 1800:
        return False
    key = str(created) + '/' + str(last.get('session_id'))
    if key == health['seen']:
        return False
    health['seen'] = key
    voice = str(last.get('voiceModelID', '')).lower()
    error = str(last.get('error') or '').lower()
    warning = str(last.get('warning') or '').lower()
    cloud_issue = any(word in error+' '+warning for word in
                      ('cloud', 'offline fallback', 'switched to offline', 'free words'))
    if cloud_issue or voice.startswith('sv-') or last.get('cloud_combined'):
        mode = 'cloud'
    elif 'parakeet' in voice:
        mode = FALLBACK
    elif 'cohere' in voice:
        mode = 'offline'
    else:
        return True
    if error and any(s in error for s in ('microphone','silence','no speech','cancel','audio must be')):
        return True
    if error or cloud_issue:
        health[mode] = created + (1800 if mode == 'cloud' else 600)
    else:
        health[mode] = 0
    return True


def target_for(models, online, usage, health, now, language="en", order=MODES):
    options = {m['value'] for m in models['processingOptions']}
    allow_cloud = (choose(online, usage, now) == 'cloud'
                   and models.get('credentials', {}).get('available') is True)
    candidates = [m for m in order if m in options and
                  (allow_cloud if m == 'cloud' else language in LANGUAGES[m])]
    for mode in candidates:
        if health[mode] <= now:
            return mode
    # If all candidates failed, retry the earliest eligible local engine first.
    local = [m for m in candidates if m != 'cloud']
    return min(local, key=health.get) if local else ('cloud' if candidates else None)


def offer_copy(text):
    """Only put recovered text on the clipboard after a deliberate click."""
    try:
        result = subprocess.run(
            ['/usr/bin/notify-send', '-a', 'Superwhisper', '-t', '20000',
             '--action=copy=Copy text', 'Dictation recovered offline',
             'Your transcript is also in Superwhisper History.'],
            capture_output=True, timeout=30)
        if result.stdout.strip() == b'copy':
            subprocess.run(['/usr/bin/wl-copy'], input=text.encode(), timeout=5, check=True)
    except (OSError, subprocess.SubprocessError):
        notify('Recovered offline. Copy your transcript from Superwhisper History.')


def failed_cloud(last):
    return (bool(last.get('error')) and not last.get('text') and
            not last.get('inserted_text') and last.get('recording_device') != 'From File' and
            str(last.get('voiceModelID', '')).startswith('sv-') and
            not any(x in str(last['error']).lower() for x in
                    ('cancel', 'silence', 'microphone', 'no speech', 'audio must be')))


def matching_recording(last, items, language):
    # History folder names can differ from the original creation timestamp.
    matches = []
    for item in items:
        meta = item.get('metadata') or {}
        linux = meta.get('linux') or {}
        stamp = str(item.get('timestamp', ''))
        if (linux.get('createdAt') == last['createdAt'] and linux.get('error') == last['error']
                and meta.get('modelKey') == last.get('voiceModelID') and not meta.get('result')
                and meta.get('recordingDevice') != 'From File' and item.get('audioPath')
                and meta.get('languageSelected') in (None, language, 'auto')
                and stamp.isascii() and stamp.isdecimal()):
            matches.append(stamp)
    return matches[0] if len(matches) == 1 else None


class Router:
    recovery = None
    started = float('inf')

    def recover(self, state, target, language, now):
        job = self.recovery
        last = state.get('last') or {}
        if now >= job['deadline']:
            self.recovery = None
            notify('Recovery timed out. Check Superwhisper History.')
            return
        if 'retry' in job:
            if last.get('session_id') == job['retry']:
                self.recovery = None
                text = last.get('text')
                if (not last.get('error') and isinstance(text, str) and text.strip()
                        and not last.get('cloud_combined') and last.get('delivery') == 'none'):
                    Thread(target=offer_copy, args=(text,), daemon=True).start()
                else:
                    notify('Check Superwhisper History for the retry result.')
                return
            if last.get('session_id') != job['original']:
                self.recovery = None
                notify('A newer dictation arrived. Check History for the previous one.')
                return
            return 1
        if (last.get('session_id') != job['original'] or last.get('createdAt') != job['created']
                or not failed_cloud(last)):
            self.recovery = None
            return
        if target not in ('offline_lite', 'offline') or target not in self.prefs['order']:
            return 3
        stamp = matching_recording(last, sw('history','list','--limit','10')['items'], language)
        if not stamp:
            if now < job['detected'] + 10:
                return 2
            self.recovery = None
            notify('No matching saved audio for offline recovery. Check History.')
            return
        # Recheck the live selection and queue just before the native retry.
        check = sw('status')
        if (check['phase'] not in ('idle','idle_sleep','failed') or check.get('waiting')
                or (check.get('last') or {}).get('session_id') != job['original']
                or sw('models','show')['processing'] != target):
            return 2
        # Consume the job before submission. A timeout may still mean it ran.
        self.recovery = None
        try:
            answer = sw('history', 'retry', stamp)
            if answer.get('ok') and type(answer.get('session_id')) is int:
                job['retry'] = answer['session_id']
                self.recovery = job
                return 1
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        notify('Could not confirm offline recovery. Check Superwhisper History.')

    def __init__(self):
        self.pending = 0
        self.started = int(time.time())
        self.health = load_health()
        self.alert = None
        self.request = None
        self.monitors = []
        self.network = Gio.DBusProxy.new_for_bus_sync(
            Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None,
            'org.freedesktop.NetworkManager', '/org/freedesktop/NetworkManager',
            'org.freedesktop.NetworkManager', None)
        self.network.connect('g-properties-changed', self.properties)
        self.network.connect('notify::g-name-owner', self.schedule)
        for path in (CONFIG, RECORDINGS):
            try:
                monitor = Gio.File.new_for_path(str(path)).monitor_directory(
                    Gio.FileMonitorFlags.WATCH_MOVES, None)
                monitor.connect('changed', self.changed)
                self.monitors.append(monitor)
            except GLib.Error:
                print('File monitor unavailable, using periodic checks')
        self.prefs = load_preferences()
        self.automatic = self.prefs['enabled']
        self.mode = 'busy' if self.automatic else 'paused'
        # A buffered reader can hide the next rapid edit from the GLib fd watch.
        self.commands = os.fdopen(os.dup(sys.stdin.fileno()), 'rb', buffering=0)
        GLib.io_add_watch(self.commands, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.command)
        GLib.timeout_add_seconds(60, self.periodic)
        GLib.timeout_add_seconds(25, self.report)
        self.schedule()

    def command(self, stream, condition):
        if condition & (GLib.IO_HUP | GLib.IO_ERR):
            loop.quit()
            return False
        line = stream.readline(512)
        if not line:
            loop.quit()
            return False
        try:
            prefs = preferences(json.loads(line))
            PREFS.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = PREFS.with_suffix('.tmp')
            tmp.write_text(json.dumps(prefs))
            tmp.replace(PREFS)
            self.prefs = prefs
            self.automatic = prefs['enabled']
            self.recovery = None
            self.started = time.time()
            self.request = None
            self.mode = 'busy' if self.automatic else 'paused'
            self.report()
            self.schedule()
        except (OSError, ValueError, TypeError, KeyError):
            self.mode = 'error'
            self.report()
        return True

    def report(self):
        usage = quota() if self.automatic else None
        remaining = -1
        if usage and usage[2] > time.time():
            remaining = min(999999999, max(0, usage[1]-usage[0]))
        print(json.dumps(dict(mode=self.mode, remaining=remaining, **self.prefs)), flush=True)
        return True

    def properties(self, proxy, changed, invalid):
        if {'Connectivity', 'State'}.intersection(list(changed.unpack()) + list(invalid)):
            self.schedule()

    def changed(self, monitor, file, other, event):
        for f in (file, other):
            if f and (f.get_basename() in ('cloud-usage.json', 'cloud-device-id', 'preferences.json',
                                           'cloud-credentials.json') or f.get_basename().isdigit()):
                self.schedule()
                break

    def schedule(self, *_):
        if self.pending:
            GLib.source_remove(self.pending)
        self.pending = GLib.timeout_add(750, self.check)

    def periodic(self):
        if not self.pending:
            self.schedule()
        return True

    def online(self):
        value = self.network.get_cached_property('Connectivity')
        return bool(self.network.get_name_owner() and value and value.unpack() == 4)

    def reconcile(self):
        self.mode = 'busy'
        if not self.automatic:
            self.mode = 'paused'
            return
        if active('superwhisper-route.service'):
            self.mode = 'conflict'
            return
        if not active('superwhisper.service'):
            self.mode = 'waiting'
            return
        state = sw('status')
        now = time.time()
        last = state.get('last') or {}
        if observe(self.health, last, now):
            if (failed_cloud(last) and self.started <= last['createdAt'] and
                    now - last['createdAt'] <= 120 and type(last.get('session_id')) is int
                    and 'cloud' in self.prefs['order'] and self.health['cloud'] > now):
                self.recovery = dict(original=last['session_id'], created=last['createdAt'],
                                     detected=now, deadline=now+120)
                self.alert = 'cloud'
            try:
                STATE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                tmp = STATE.with_suffix('.tmp')
                tmp.write_text(json.dumps(self.health))
                tmp.replace(STATE)
            except OSError:
                print('Cooldown saved in memory only')
        if state['phase'] not in ('idle', 'idle_sleep', 'failed') or state.get('waiting'):
            return 3
        models = sw('models', 'show')
        if self.request:
            requested, deadline = self.request
            if models['processing'] == requested:
                self.request = None
            elif now < deadline:
                return 3
            else:
                self.health[requested] = now + 300
                self.request = None
        lang = sw('general', 'show')['config']['language']
        target = target_for(models, self.online(), quota(), self.health, now, lang,
                            self.prefs['order'])
        if not target:
            self.mode = 'missing'
            if self.alert != 'missing':
                notify('No eligible mode. Check routing and model downloads. Current mode unchanged.')
            self.alert = 'missing'
            return 30
        if models['processing'] != target:
            state = sw('status')
            if state['phase'] not in ('idle', 'idle_sleep', 'failed') or state.get('waiting'):
                return 3
            try:
                sw('models', 'select', target)
            except (subprocess.SubprocessError, ValueError, OSError):
                self.health[target] = now + 300
                raise
            self.request = (target, now + 20)
            return 3
        self.mode = target
        if self.recovery:
            return self.recover(state, target, lang, now)
        if self.health['cloud'] > now and target != 'cloud':
            if self.alert != 'cloud':
                notify('Cloud unavailable. Using local dictation.')
            self.alert = 'cloud'
        else:
            self.alert = None

    def check(self):
        self.pending = 0
        try:
            delay = self.reconcile()
        except Exception as error:
            print('Retrying after', type(error).__name__)
            self.mode = 'error'
            delay = 10
        self.report()
        if delay:
            self.pending = GLib.timeout_add_seconds(delay, self.check)
        return False


if __name__ == '__main__':
    os.umask(0o077)
    loop = GLib.MainLoop()
    router = Router()
    loop.run()
