package com.soundbridge.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.IBinder
import android.os.PowerManager

/**
 * 前台服务：保证息屏、切后台时音频链路不断。
 *
 * 同时持有 PARTIAL_WAKE_LOCK 与低延迟 WifiLock，避免息屏后系统把 WiFi 切入
 * 省电监听周期（100~300 ms 抖动）导致音频卡顿断流。
 */
class BridgeService : Service() {

    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null

    override fun onCreate() {
        super.onCreate()
        createChannel()
        startForegroundCompat("等待电脑连接", microphone = false)
        acquireLocks()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            EngineHolder.stopAll()
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        val text = intent?.getStringExtra(EXTRA_TEXT) ?: "等待电脑连接"
        val microphone = intent?.getBooleanExtra(EXTRA_MICROPHONE, false) == true
        // 每次 onStartCommand 都调用 startForegroundCompat：
        // 1. 满足 Android 12+ startForegroundService 必须及时调用 startForeground 的要求；
        // 2. 切回仅音响或断开时，能正确把前台服务类型从 microphone 降回 mediaPlayback。
        startForegroundCompat(text, microphone = microphone)
        return START_NOT_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        releaseLocks()
        super.onDestroy()
    }

    private fun startForegroundCompat(text: String, microphone: Boolean) {
        val notification = buildNotification(text)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            var type = ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
            if (microphone) type = type or ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            try {
                startForeground(NOTIF_ID, notification, type)
                return
            } catch (_: Exception) {
                // Android 14+ 在无麦克风权限或后台升级 microphone 类型时可能抛
                // SecurityException / ForegroundServiceStartNotAllowedException；
                // 回退到纯 mediaPlayback 或更新通知，不让服务崩溃。
                try {
                    startForeground(
                        NOTIF_ID,
                        notification,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
                    )
                    return
                } catch (_: Exception) {
                    val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
                    nm.notify(NOTIF_ID, notification)
                    return
                }
            }
        }
        try {
            startForeground(NOTIF_ID, notification)
        } catch (_: Exception) {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            nm.notify(NOTIF_ID, notification)
        }
    }

    @Suppress("DEPRECATION")
    private fun acquireLocks() {
        try {
            val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
            wakeLock = pm.newWakeLock(
                PowerManager.PARTIAL_WAKE_LOCK,
                "soundbridge:audio"
            ).apply {
                setReferenceCounted(false)
                acquire()
            }
        } catch (_: Exception) {}
        try {
            val wm = applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
            val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                WifiManager.WIFI_MODE_FULL_LOW_LATENCY
            } else {
                WifiManager.WIFI_MODE_FULL_HIGH_PERF
            }
            wifiLock = wm.createWifiLock(mode, "soundbridge:wifi").apply {
                setReferenceCounted(false)
                acquire()
            }
        } catch (_: Exception) {}
    }

    private fun releaseLocks() {
        try { wakeLock?.release() } catch (_: Exception) {}
        wakeLock = null
        try { wifiLock?.release() } catch (_: Exception) {}
        wifiLock = null
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                "音频桥接",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "保持手机与电脑的音频链路"
                setShowBadge(false)
            }
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            nm.createNotificationChannel(ch)
        }
    }

    private fun buildNotification(text: String): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pi = PendingIntent.getActivity(
            this, 0, openIntent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val stopIntent = Intent(this, BridgeService::class.java).apply {
            action = ACTION_STOP
        }
        val stopPi = PendingIntent.getService(
            this, 1, stopIntent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val stopAction = Notification.Action.Builder(null, "断开并退出", stopPi).build()
        return Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("SoundBridge")
            .setContentText(text)
            .setSmallIcon(R.drawable.ic_stat_soundbridge)
            .setOngoing(true)
            .setContentIntent(pi)
            .addAction(stopAction)
            .build()
    }

    companion object {
        private const val CHANNEL_ID = "soundbridge"
        private const val NOTIF_ID = 1001
        private const val EXTRA_TEXT = "text"
        private const val EXTRA_MICROPHONE = "microphone"
        private const val ACTION_STOP = "com.soundbridge.app.ACTION_STOP"

        fun update(context: Context, text: String, microphone: Boolean = false) {
            val appCtx = context.applicationContext
            val i = Intent(appCtx, BridgeService::class.java)
                .putExtra(EXTRA_TEXT, text)
                .putExtra(EXTRA_MICROPHONE, microphone)
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    appCtx.startForegroundService(i)
                } else {
                    appCtx.startService(i)
                }
            } catch (_: Exception) {
                try {
                    appCtx.startService(i)
                } catch (_: Exception) {}
            }
        }

        fun stop(context: Context) {
            try {
                context.applicationContext.stopService(
                    Intent(context.applicationContext, BridgeService::class.java)
                )
            } catch (_: Exception) {}
        }
    }
}
