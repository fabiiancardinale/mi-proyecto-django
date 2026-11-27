import 'dart:convert';

import 'package:ematel_app/api/cliente_api.dart';
import 'package:ematel_app/api/modelos.dart';
import 'package:ematel_app/notificaciones.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

Notificacion _n(String id) => Notificacion(id: id, tipo: '7d', titulo: 't', cuerpo: 'c');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('filtrarNuevas deja solo las que no se mostraron, sin repetir', () {
    final nuevas = filtrarNuevas([_n('a'), _n('b'), _n('b'), _n('c')], ['a']);
    expect(nuevas.map((n) => n.id), ['b', 'c']);
  });

  test('la API entrega las notificaciones del servidor', () async {
    FlutterSecureStorage.setMockInitialValues({});
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') {
        return http.Response(jsonEncode({'access': 'a', 'refresh': 'r'}), 200);
      }
      expect(r.url.path, '/api/notificaciones/');
      return http.Response.bytes(
        utf8.encode(jsonEncode({
          'notificaciones': [
            {'id': 'mant-1-2026-12-04-7d', 'tipo': '7d', 'titulo': 'Mantención en 7 días', 'cuerpo': 'x', 'user_id': 3},
          ],
          'revisar_cada_horas': 3,
        })),
        200,
      );
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');
    final [n] = await api.notificaciones();
    expect(n.titulo, 'Mantención en 7 días');
    expect(n.usuarioId, 3);
  });
}
