package com.namastebuddha.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.RingtoneManager;
import android.os.Build;

/** Shared notification channels and posting helpers for ERP alerts. */
public class Notifications {
    public static final String CHANNEL = "namaste_alerts";
    public static final String CHANNEL_BG = "namaste_bg";
    public static final int FOREGROUND_ID = 4101;

    public static void ensureChannel(Context c) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationManager nm = c.getSystemService(NotificationManager.class);
            if (nm == null) return;
            if (nm.getNotificationChannel(CHANNEL) == null) {
                NotificationChannel ch = new NotificationChannel(CHANNEL, "ERP live alerts",
                        NotificationManager.IMPORTANCE_HIGH);
                ch.setDescription("New admissions, payments, schedules and invoices");
                ch.enableVibration(true);
                ch.setVibrationPattern(new long[]{0, 450, 150, 450, 150, 450, 400, 450});
                ch.setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE),
                        new AudioAttributes.Builder()
                                .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                                .build());
                ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
                nm.createNotificationChannel(ch);
            }
            if (nm.getNotificationChannel(CHANNEL_BG) == null) {
                NotificationChannel bg = new NotificationChannel(CHANNEL_BG, "Background watcher",
                        NotificationManager.IMPORTANCE_MIN);
                bg.setShowBadge(false);
                nm.createNotificationChannel(bg);
            }
        }
    }

    private static PendingIntent openIntent(Context c) {
        Intent i = new Intent(c, MainActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT;
        if (Build.VERSION.SDK_INT >= 23) flags |= PendingIntent.FLAG_IMMUTABLE;
        return PendingIntent.getActivity(c, 0, i, flags);
    }

    public static Notification foreground(Context c) {
        ensureChannel(c);
        Notification.Builder b = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(c, CHANNEL_BG)
                : new Notification.Builder(c);
        b.setSmallIcon(R.drawable.ic_launcher)
                .setContentTitle("Namaste Buddha")
                .setContentText("Watching for new admissions, payments and schedules")
                .setOngoing(true)
                .setContentIntent(openIntent(c));
        return b.build();
    }

    public static void post(Context c, String title, String body) {
        ensureChannel(c);
        NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;
        Notification.Builder b = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(c, CHANNEL)
                : new Notification.Builder(c);
        b.setSmallIcon(R.drawable.ic_launcher)
                .setContentTitle(title == null ? "Namaste Buddha" : title)
                .setContentText(body == null ? "" : body)
                .setStyle(new Notification.BigTextStyle().bigText(body == null ? "" : body))
                .setAutoCancel(true)
                .setContentIntent(openIntent(c))
                .setCategory(Notification.CATEGORY_MESSAGE)
                .setVisibility(Notification.VISIBILITY_PUBLIC);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            b.setPriority(Notification.PRIORITY_MAX)
                    .setDefaults(Notification.DEFAULT_SOUND | Notification.DEFAULT_VIBRATE | Notification.DEFAULT_LIGHTS);
        }
        try {
            nm.notify((int) (System.currentTimeMillis() & 0xFFFFFF), b.build());
        } catch (SecurityException ignored) {
            // POST_NOTIFICATIONS not granted yet; the in-app banner still rings.
        }
    }
}
