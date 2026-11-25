import 'dart:convert';

import 'package:ematel_app/api/cliente_api.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

http.Response _json(Object cuerpo, [int codigo = 200]) =>
    http.Response.bytes(utf8.encode(jsonEncode(cuerpo)), codigo, headers: {'content-type': 'application/json'});

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() => FlutterSecureStorage.setMockInitialValues({}));

  test('inicia sesión, guarda tokens y normaliza el servidor', () async {
    final api = ClienteApi(cliente: MockClient((r) async {
      expect(r.url.toString(), 'http://82.25.79.89/api/auth/token/');
      return _json({'access': 'a1', 'refresh': 'r1'});
    }));
    await api.iniciarSesion('hotel', 'x', servidor: '82.25.79.89/');
    expect(api.tieneSesion, isTrue);

    final otra = ClienteApi();
    expect(await otra.cargar(), isTrue);
    expect(otra.servidor, 'http://82.25.79.89');
  });

  test('si la conexión se corta una vez, reintenta y funciona', () async {
    var llamadas = 0;
    final api = ClienteApi(cliente: MockClient((r) async {
      llamadas++;
      if (llamadas == 1) throw http.ClientException('Connection closed before full header was received');
      return _json({'access': 'a1', 'refresh': 'r1'});
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');
    expect(api.tieneSesion, isTrue);
    expect(llamadas, 2);
  });

  test('si la conexión falla dos veces, muestra el error', () async {
    var llamadas = 0;
    final api = ClienteApi(cliente: MockClient((r) async {
      llamadas++;
      throw http.ClientException('Connection refused');
    }));
    await expectLater(
      api.iniciarSesion('hotel', 'x', servidor: 'http://s'),
      throwsA(isA<ErrorApi>().having((e) => e.mensaje, 'mensaje', contains('No se pudo conectar'))),
    );
    expect(llamadas, 2);
  });

  test('credenciales malas dan un mensaje claro', () async {
    final api = ClienteApi(cliente: MockClient((_) async => _json({'detail': 'x'}, 401)));
    expect(
      () => api.iniciarSesion('hotel', 'mala', servidor: 'http://s'),
      throwsA(isA<ErrorApi>().having((e) => e.mensaje, 'mensaje', contains('incorrectos'))),
    );
  });

  test('renueva el token caducado y reintenta', () async {
    final rutas = <String>[];
    final api = ClienteApi(cliente: MockClient((r) async {
      rutas.add('${r.method} ${r.url.path} ${r.headers['Authorization'] ?? ''}'.trim());
      if (r.url.path == '/api/auth/token/') return _json({'access': 'viejo', 'refresh': 'r1'});
      if (r.url.path == '/api/auth/refresh/') return _json({'access': 'nuevo'});
      if (r.headers['Authorization'] == 'Bearer viejo') return _json({'detail': 'expirado'}, 401);
      return _json([]);
    }));
    await api.iniciarSesion('jefe', 'x', servidor: 'http://s');
    expect(await api.clientes(), isEmpty);
    expect(rutas, [
      'POST /api/auth/token/',
      'GET /api/clientes/ Bearer viejo',
      'POST /api/auth/refresh/',
      'GET /api/clientes/ Bearer nuevo',
    ]);
  });

  test('si el refresh también caducó, pide iniciar sesión otra vez', () async {
    FlutterSecureStorage.setMockInitialValues({'access': 'a', 'refresh': 'r'});
    final api = ClienteApi(cliente: MockClient((r) async => _json({'detail': 'x'}, 401)));
    await api.cargar();
    await expectLater(api.panel(), throwsA(isA<SesionExpirada>()));
    expect(api.tieneSesion, isFalse);
  });

  test('registrar envía solo los campos con valor y muestra errores del servidor', () async {
    Map<String, dynamic>? enviado;
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      enviado = jsonDecode(r.body) as Map<String, dynamic>;
      if (enviado!['month'] == 'xyz') {
        return _json({'errores': {'month': ['Mes inválido.']}}, 400);
      }
      return _json({'creado': false, 'registro': {}});
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');

    expect(await api.registrarConsumo(anio: 2026, mes: 'nov', gas: 120.5), isFalse);
    expect(enviado, {'year': 2026, 'month': 'nov', 'm3_gas': 120.5});

    await expectLater(
      api.registrarConsumo(anio: 2026, mes: 'xyz', gas: 1),
      throwsA(isA<ErrorApi>().having((e) => e.errores['month'], 'errores', ['Mes inválido.'])),
    );
  });

  test('registrar envía los datos de la boleta que tienen valor', () async {
    Map<String, dynamic>? enviado;
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      enviado = jsonDecode(r.body) as Map<String, dynamic>;
      return _json({'creado': true, 'registro': {}});
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');

    await api.registrarConsumo(
      anio: 2026,
      mes: 'oct',
      costo: 6445906,
      boleta: {'boleta_numero': '66197181', 'fecha_emision': '2026-10-21', 'factor': null, 'archivo_fuente': ''},
    );
    expect(enviado, {
      'year': 2026,
      'month': 'oct',
      'cost': 6445906,
      'boleta_numero': '66197181',
      'fecha_emision': '2026-10-21',
    });
  });

  test('importar Excel: vista previa sin modo y confirmación con modo', () async {
    final pedidos = <String>[];
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      expect(r.url.path, '/api/consumption/importar/');
      expect(r.headers['content-type'], startsWith('multipart/form-data'));
      final cuerpo = latin1.decode(r.bodyBytes);
      expect(cuerpo, contains('filename="consumos.xlsx"'));
      final confirmar = cuerpo.contains('name="confirmar"');
      pedidos.add(confirmar ? 'confirmar ${cuerpo.contains('reemplazar') ? 'reemplazar' : '?'}' : 'previa');
      if (!confirmar) return _json({'total': 2, 'nuevos': 1, 'existentes': 1, 'filas': [], 'errores': []});
      return _json({'ok': true, 'creados': 1, 'actualizados': 1, 'omitidos': 0, 'mensaje': 'Excel cargado'});
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');

    final previa = await api.importarExcel(bytes: [80, 75, 3, 4], nombre: 'consumos.xlsx');
    expect(previa['existentes'], 1);
    final r = await api.importarExcel(bytes: [80, 75, 3, 4], nombre: 'consumos.xlsx', modo: 'reemplazar');
    expect(r['mensaje'], 'Excel cargado');
    expect(pedidos, ['previa', 'confirmar reemplazar']);
  });

  test('importar Excel muestra el error del servidor', () async {
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      return _json({'error': 'No se pudo abrir el archivo.'}, 400);
    }));
    await api.iniciarSesion('hotel', 'x', servidor: 'http://s');
    await expectLater(
      api.importarExcel(bytes: [1], nombre: 'x.xlsx'),
      throwsA(isA<ErrorApi>().having((e) => e.mensaje, 'mensaje', 'No se pudo abrir el archivo.')),
    );
  });

  test('administración: editar usa PATCH y eliminar acepta respuesta vacía', () async {
    final vistas = <String>[];
    final api = ClienteApi(cliente: MockClient((r) async {
      if (r.url.path == '/api/auth/token/') return _json({'access': 'a', 'refresh': 'r'});
      vistas.add('${r.method} ${r.url.path} ${r.body}');
      if (r.method == 'DELETE') return http.Response('', 204);
      return _json({'id': 7, 'username': 'hotel', 'link': 'https://w/1', 'es_admin': false, 'is_active': true});
    }));
    await api.iniciarSesion('jefe', 'x', servidor: 'http://s');

    final f = await api.editarCliente(7, {'link': 'https://w/1'});
    expect(f.link, 'https://w/1');
    expect(f.tieneLink, isTrue);
    await api.eliminarCliente(7);
    expect(vistas, ['PATCH /api/clientes/7/ {"link":"https://w/1"}', 'DELETE /api/clientes/7/ ']);
  });
}
