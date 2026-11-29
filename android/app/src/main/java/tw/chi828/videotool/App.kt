package tw.chi828.videotool

import android.app.Application

class App : Application() {
    override fun onCreate() {
        super.onCreate()
        UiPrefs.load(this)
        Notify.createChannels(this)
        Engine.start(this)
        Subs.schedule(this)
    }
}
