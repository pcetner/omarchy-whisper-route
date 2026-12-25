import unittest
from unittest.mock import patch, Mock
import route

class TestRoute(unittest.TestCase):
    def test_policy(self):
        for online, usage, expected in [
            (True,(99,100,200),'cloud'), (False,(0,100,200),'offline_lite'),
            (True,(100,100,200),'offline_lite'), (True,(101,100,200),'offline_lite'),
            (True,(100,100,100),'cloud'), (False,(100,100,100),'offline_lite'),
            (True,None,'offline_lite'), (True,(0,0,50),'offline_lite')]:
            self.assertEqual(route.choose(online, usage, 100), expected)

    def setUp(self):
        self.router = route.Router.__new__(route.Router)
        from tempfile import TemporaryDirectory
        from pathlib import Path
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        state = patch.object(route,'STATE',Path(temp.name)/'health.json')
        state.start()
        self.addCleanup(state.stop)
        self.router.health = dict.fromkeys(route.MODES, 0) | {'seen':''}
        self.router.automatic = True
        self.router.prefs = dict(enabled=True,order=list(route.MODES),reserve=0)
        self.router.request = self.router.alert = None
        self.router.online = lambda: True
        self.models = dict(processing='cloud',credentials={'available':True},
                           processingOptions=[dict(value=m) for m in route.MODES])
        self.status = dict(phase='idle_sleep', waiting=[])
        self.calls = []
        def cli(*args):
            if args == ('general','show'): return {'config':{'language':'en'}}
            if args == ('status',): return self.status
            if args == ('models','show'): return self.models
            self.calls.append(args)
        for name, value in [('sw',cli),('quota',lambda:(10,20,2000)),
                            ('active',lambda unit: unit=='superwhisper.service'),('notify',lambda *_:None)]:
            mock = patch.object(route,name,value)
            mock.start()
            self.addCleanup(mock.stop)

    def test_busy(self):
        self.router.online=lambda:False
        for phase, waiting in [('recording',[]),('processing',[]),('idle',[1])]:
            self.status.update(phase=phase, waiting=waiting)
            self.assertEqual(self.router.reconcile(),3)
            self.assertFalse(self.calls)

    def test_offline_and_reconnect(self):
        self.router.online=lambda:False
        self.router.reconcile()
        self.assertEqual(self.calls[-1][-1],'offline_lite')
        self.models['processing']='offline_lite'
        self.router.online=lambda:True
        self.router.reconcile()
        self.assertEqual(self.calls[-1][-1],'cloud')

    def test_cooldown(self):
        h=self.router.health
        last=dict(session_id=5,createdAt=100,voiceModelID='sv-1',error='timeout')
        self.assertTrue(route.observe(h,last,102))
        self.assertFalse(route.observe(h,last,104))
        self.assertEqual(route.target_for(self.models,True,(1,10,5000),h,105),'offline_lite')
        self.assertEqual(route.target_for(self.models,True,(1,10,5000),h,1901),'cloud')
        self.assertNotIn('timeout',str(h))

    def test_lite_error(self):
        self.router.online=lambda:False
        now=route.time.time()
        route.observe(self.router.health,dict(createdAt=now,voiceModelID='parakeet',error='worker died'),now)
        self.router.reconcile()
        self.assertEqual(self.calls[-1][-1],'offline')

    def test_missing(self):
        self.models['credentials']['available']=False
        self.models['processingOptions'].pop(1)
        self.router.reconcile()
        self.assertEqual(self.calls[-1][-1],'offline')
        self.router.request=None
        self.models['processingOptions'].pop()
        self.assertEqual(self.router.reconcile(),30)

    def test_silent_failure(self):
        self.router.online=lambda:False
        self.router.request=('offline_lite',0)
        self.router.reconcile()
        self.assertEqual(self.calls[-1][-1],'offline')

    def test_conflict(self):
        self.router.online=lambda:False
        with patch.object(route,'active',return_value=True):
            self.router.reconcile()
        self.assertFalse(self.calls)

    def test_native_warning(self):
        h=self.router.health
        route.observe(h,dict(createdAt=50,warning='Offline fallback: connection',voiceModelID='cohere'),55)
        self.assertEqual(h['cloud'],1850)

    def test_stale_error(self):
        self.assertFalse(route.observe(self.router.health,dict(createdAt=100,error='cloud'),2200))

    def test_no_opt_in(self):
        self.router.automatic = False
        with patch.object(route,'sw') as cli:
            self.router.reconcile()
            cli.assert_not_called()
        self.assertEqual(self.router.mode,'paused')

    def test_language(self):
        h = self.router.health
        self.assertEqual(route.target_for(self.models,False,None,h,1,'ja'),'offline')
        self.assertIsNone(route.target_for(self.models,False,None,h,1,'xx'))

    def test_markup(self):
        self.models['processingOptions'] = [{'value':'<img src="remote">'}]
        self.assertIsNone(route.target_for(self.models,True,(1,10,20),self.router.health,1))
        from pathlib import Path
        widget = Path(__file__).with_name('Panel.qml').read_text()
        self.assertIn('textFormat: Text.PlainText', widget)

    def test_permutations_and_subsets(self):
        import itertools
        h=self.router.health
        for size in (1,2,3):
            for order in itertools.permutations(route.MODES, size):
                self.assertEqual(route.target_for(self.models,True,(1,100,200),h,100,order=order),order[0])
                expected=next((m for m in order if m!='cloud'),None)
                self.assertEqual(route.target_for(self.models,False,None,h,100,order=order),expected)

    def test_bad_policy(self):
        for order in ([], ['cloud','cloud'], ['<img>'], 'cloud'):
            with self.assertRaises(ValueError):
                route.preferences(dict(enabled=True,order=order,reserve=0))

    def test_save_and_manual(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from io import StringIO
        import json
        with TemporaryDirectory() as d, patch.object(route,'PREFS',Path(d)/'routing.json'), \
                patch.object(self.router,'report'),patch.object(self.router,'schedule'):
            for enabled in (True,False):
                prefs=dict(enabled=enabled,order=['offline','offline_lite'])
                self.router.command(StringIO(json.dumps(prefs)),route.GLib.IO_IN)
                self.assertEqual(route.load_preferences(),prefs)
                self.assertEqual(self.router.automatic,enabled)

    def test_defaults_and_upgrade(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import json
        with TemporaryDirectory() as d, patch.object(route,'PREFS',Path(d)/'routing.json'):
            self.assertEqual(route.load_preferences(),dict(enabled=False,order=['cloud','offline_lite']))
            old=dict(enabled=True,order=list(route.MODES),reserve=0)
            route.PREFS.write_text(json.dumps(old))
            self.assertEqual(route.load_preferences(),dict(enabled=True,order=list(route.MODES)))

    def failure(self):
        now=int(route.time.time())
        self.router.started=now-5
        last=dict(session_id=42,createdAt=now,voiceModelID='sv-1',error='Cloud allowance exhausted')
        self.status.update(phase='failed',last=last)
        self.record=dict(timestamp=str(now+1),audioPath='/fixture/Output.ogg',metadata=dict(
            modelKey='sv-1',result='',languageSelected='en',linux=dict(createdAt=now,error=last['error'])))
        return last

    def test_recover_once(self):
        self.failure()
        self.router.reconcile()
        self.assertEqual(self.calls,[('models','select','offline_lite')])
        self.models['processing']='offline_lite'
        saved=route.sw
        def cli(*args):
            if args[:2]==('history','list'):return dict(items=[self.record])
            if args[:2]==('history','retry'):return dict(ok=True,session_id=43)
            return saved(*args)
        with patch.object(route,'sw',side_effect=cli) as sw, patch.object(route,'Thread') as thread:
            self.router.reconcile()
            self.router.reconcile()
            self.status.update(phase='idle',last=dict(session_id=43,text='Recovered',delivery='none',
                voiceModelID='parakeet',createdAt=int(route.time.time())))
            self.router.reconcile()
            self.router.reconcile()
            self.assertEqual([c.args for c in sw.call_args_list if c.args[:2]==('history','retry')],
                             [('history','retry',self.record['timestamp'])])
            thread.assert_called_once_with(target=route.offer_copy,args=('Recovered',),daemon=True)
            self.assertIsNone(self.router.recovery)

    def test_no_ambiguous_or_wrong_recording(self):
        last=self.failure()
        for rows in [[],[self.record,self.record],[dict(self.record,audioPath=None)],
                     [dict(self.record,metadata=dict(self.record['metadata'],result='already done'))]]:
            self.assertIsNone(route.matching_recording(last,rows,'en'))
        self.assertIsNone(route.matching_recording(last,[self.record],'fr'))

    def test_no_replay(self):
        last=self.failure()
        for updates in [dict(text='native success'),dict(error='cancelled'),
                        dict(recording_device='From File'),dict(voiceModelID='parakeet')]:
            self.assertFalse(route.failed_cloud(last|updates))
        self.router.started=last['createdAt']+1
        self.router.reconcile()
        self.assertIsNone(self.router.recovery)

    def test_newer_dictation(self):
        self.failure()
        self.router.reconcile()
        self.status['last']=dict(session_id=44,text='newer')
        self.models['processing']='offline_lite'
        self.router.reconcile()
        self.assertIsNone(self.router.recovery)
        self.assertFalse(any(c[0]=='history' for c in self.calls))

    def test_copy_is_explicit(self):
        with patch.object(route.subprocess,'run',return_value=Mock(stdout=b'')) as run:
            route.offer_copy('private')
            self.assertEqual(run.call_count,1)
            self.assertNotIn('private',str(run.call_args))
            run.return_value.stdout=b'copy\n'
            route.offer_copy('private')
            self.assertEqual(run.call_args.kwargs['input'],b'private')

    def test_last_word(self):
        self.assertEqual(route.choose(True,(9999,10000,200),100),'cloud')
        self.assertEqual(route.choose(True,(10000,10000,200),100),'offline_lite')

if __name__=='__main__':
    unittest.main()
