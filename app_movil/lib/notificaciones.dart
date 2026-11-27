/// Notificaciones de mantención en el teléfono.
///
/// No usa Firebase: cada 3 horas, aunque la app esté cerrada, Android corre
/// una tarea en segundo plano (WorkManager) que consulta /api/notificaciones/
/// y muestra las que no haya mostrado antes. También revisa al abrir la app.
library;

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:workmanager/workmanager.dart';

import 'api/cliente_api.dart';
import 'api/modelos.dart';

const _tarea = 'ematel.revisar-avisos';
const _claveVistos = 'notificaciones_vistas';
const _maxVistos = 200;

final _plugin = FlutterLocalNotificationsPlugin();

const _detalles = NotificationDetails(
  android: AndroidNotificationDetails(
    'avisos_mantencion',
    'Avisos de mantención',
    channelDescription: 'Mantenciones de calderas por vencer o vencidas',
    importance: Importance.high,
    priority: Priority.high,
    icon: 'ic_notificacion',
    color: Color(0xFF0B6BCB),
  ),
  iOS: DarwinNotificationDetails(),
);

/// Solo Android e iOS muestran notificaciones del sistema.
bool get soportado =>
    !kIsWeb && (defaultTargetPlatform == TargetPlatform.android || defaultTargetPlatform == TargetPlatform.iOS);

Future<void> _inicializarPlugin() => _plugin.initialize(
      settings: const InitializationSettings(
        android: AndroidInitializationSettings('ic_notificacion'),
        // El permiso se pide después del login, no al abrir la app.
        iOS: DarwinInitializationSettings(
          requestAlertPermission: false,
          requestBadgePermission: false,
          requestSoundPermission: false,
        ),
      ),
    );

/// Se llama una vez al arrancar la app: prepara el plugin y programa la
/// revisión periódica en segundo plano.
Future<void> iniciar() async {
  if (!soportado) return;
  await _inicializarPlugin();
  await Workmanager().initialize(despachadorSegundoPlano);
  await Workmanager().registerPeriodicTask(
    _tarea,
    _tarea,
    frequency: const Duration(hours: 3),
    constraints: Constraints(networkType: NetworkType.connected),
    existingWorkPolicy: ExistingPeriodicWorkPolicy.keep,
  );
}

/// Pide permiso para mostrar notificaciones (Android 13+ e iOS).
Future<void> pedirPermiso() async {
  if (!soportado) return;
  await _plugin
      .resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>()
      ?.requestNotificationsPermission();
  await _plugin
      .resolvePlatformSpecificImplementation<IOSFlutterLocalNotificationsPlugin>()
      ?.requestPermissions(alert: true, badge: true, sound: true);
}

/// Las notificaciones que todavía no se mostraron, en el orden recibido.
List<Notificacion> filtrarNuevas(List<Notificacion> lista, Iterable<String> vistas) {
  final yaVistas = vistas.toSet();
  return [for (final n in lista) if (yaVistas.add(n.id)) n];
}

/// Consulta el servidor y muestra las notificaciones nuevas.
/// Devuelve cuántas mostró. Sin sesión iniciada no hace nada.
Future<int> revisarYMostrar({ClienteApi? api}) async {
  if (!soportado) return 0;
  final cliente = api ?? ClienteApi();
  if (api == null) await cliente.cargar();
  if (!cliente.tieneSesion) return 0;

  final lista = await cliente.notificaciones();
  final prefs = await SharedPreferences.getInstance();
  final vistas = prefs.getStringList(_claveVistos) ?? const <String>[];
  final nuevas = filtrarNuevas(lista, vistas);

  for (final n in nuevas) {
    await _plugin.show(
      id: n.id.hashCode & 0x7fffffff,
      title: n.titulo,
      body: n.cuerpo,
      notificationDetails: _detalles,
      payload: n.usuarioId?.toString(),
    );
  }
  if (nuevas.isNotEmpty) {
    final todas = [...vistas, ...nuevas.map((n) => n.id)];
    await prefs.setStringList(
      _claveVistos,
      todas.length > _maxVistos ? todas.sublist(todas.length - _maxVistos) : todas,
    );
  }
  return nuevas.length;
}

/// Punto de entrada de la tarea en segundo plano (corre sin la app abierta).
@pragma('vm:entry-point')
void despachadorSegundoPlano() {
  Workmanager().executeTask((tarea, datos) async {
    WidgetsFlutterBinding.ensureInitialized();
    try {
      await _inicializarPlugin();
      await revisarYMostrar();
    } catch (_) {
      // Sin red, sesión vencida, servidor caído: se reintenta en 3 horas.
    }
    return true;
  });
}
