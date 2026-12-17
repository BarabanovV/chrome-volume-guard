import json

from compare import check, helper, measure, session


def mixer(lab):
    with lab.play():
        lab.set(volume=.5, channelVolumes=[.4, .8], mute=True)
        measure(lab, 'initial mute', .5, .4, .8, True)
        with helper(lab, 'prototype', terminate=True):
            measure(lab, 'still muted', .5, .4, .8, True)
            lab.set(mute=False)
            measure(lab, 'unmute', .5, .4, .8, factor=.25)
            lab.set(channelVolumes=[.3, .5])
            measure(lab, 'balance', .5, .3, .5, factor=.25)
            lab.set(volume=.8)
            measure(lab, 'manual scalar', .8, .3, .5, factor=.25)
            lab.set(mute=True)
            measure(lab, 'mute', .8, .3, .5, True)
            lab.set(mute=False)
            measure(lab, 'unmute again', .8, .3, .5, factor=.25)
        measure(lab, 'SIGTERM', .8, .3, .5)
        for i in range(3):
            with helper(lab, 'prototype'):
                measure(lab, 'repeat', .8, .3, .5, factor=.25)
            measure(lab, 'EOF', .8, .3, .5)
        with helper(lab, 'prototype'):
            measure(lab, 'before mute', .8, .3, .5, factor=.25)
            lab.set(mute=True)
            measure(lab, 'muted at exit', .8, .3, .5, True)
        measure(lab, 'muted after exit', .8, .3, .5, True)
        lab.set(mute=False)
        measure(lab, 'unmute after exit', .8, .3, .5)
    with lab.play():
        measure(lab, 'manual settings persisted', .8, .3, .5)


def other_controller(lab):
    with lab.play():
        lab.set(softVolumes=[.15, .35])
        check('pre-existing effect', lab.gain(), [.15, .35])
        with helper(lab, 'prototype'):
            check('skip external effect', lab.gain(), [.15, .35])
        check('preserve external effect', lab.gain(), [.15, .35])
    with lab.play():
        with helper(lab, 'prototype'):
            measure(lab, 'start', 1., factor=.25)
            lab.set(softVolumes=[.15, .35])
            check('yield to other controller', lab.gain(), [.15, .35])
        check('no overwrite on exit', lab.gain(), [.15, .35])
    with lab.play():
        lab.set(softMute=True)
        with helper(lab, 'prototype'):
            check('existing soft mute', lab.gain(), [0., 0.])
        check('preserve soft mute', lab.gain(), [0., 0.])


def observe_mode_switch(lab):
    with lab.play():
        lab.set(volume=.5, channelVolumes=[.4, .8])
        with helper(lab, 'prototype'):
            measure(lab, 'attenuated', .5, .4, .8, factor=.25)
            lab.set(mute=False)
            measure(lab, 'same mute', .5, .4, .8, factor=.25)
            lab.set(channelVolumes=[.4, .8])
            measure(lab, 'same channels', .5, .4, .8, factor=.25)
        measure(lab, 'released', .5, .4, .8)


def raw_soft_write(lab):
    with lab.play():
        lab.set(volume=.5, channelVolumes=[.4, .8], mute=True)
        measure(lab, 'mute control', .5, .4, .8, True)
        lab.set(softVolumes=[.1, .2])
        muted = lab.gain()
        mute_flag = lab.props()['mute']
        lab.set(mute=False)
        lab.set(softVolumes=[.1, .2])
        ducked = lab.gain()
        lab.set(mute=False)
        normal = lab.gain()
        return dict(mute=mute_flag, pcm_after_soft_write=muted, pcm_ducked=ducked,
                    pcm_after_repeated_unmute=normal, soft_after_unmute=lab.props()['softVolumes'])


if __name__ == '__main__':
    for test in (mixer, other_controller, observe_mode_switch):
        with session() as server:
            test(server)
            print(test.__name__, 'PASS', flush=True)
    with session() as server:
        print('Raw PipeWire observations', json.dumps(raw_soft_write(server)))
