package com.zhugd.bydkz;

import android.app.Application;

public class BydkzApp extends Application {
    @Override
    public void onCreate() {
        super.onCreate();
        CrashLog.install(this);
    }
}
