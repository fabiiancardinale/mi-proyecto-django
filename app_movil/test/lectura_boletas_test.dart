import 'dart:convert';

import 'package:ematel_app/api/cliente_api.dart';
import 'package:ematel_app/pantallas/lectura_boletas.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:intl/date_symbol_data_local.dart';
import 'package:material_ui/material_ui.dart';

http.Response _json(Object cuerpo, [int codigo = 200]) =>
    http.Response.bytes(utf8.encode(jsonEncode(cuerpo)), codigo, headers: {'content-type': 'application/json'});

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() => FlutterSecureStorage.setMockInitialValues({'access': 'a', 'refresh': 'r', 'servidor': 'http://s'}));

  testWidgets('la revisión se dibuja sin errores de diseño', (tester) async {
    await initializeDateFormatting('es_CL');
    final api = ClienteApi(cliente: MockClient((r) async => _json({
          'filas': [
            {
              'year': 2026, 'month': 'sep', 'month_label': 'Septiembre', 'existe': true, 'archivos': [0, 1],
              'servicios': ['agua', 'gas'], 'empresa': 'Gas', 'm3_gas': 4651.26, 'm3_water': 182, 'cost': 6445906,
              'boleta_numero': '66197181', 'periodo_desde': '2026-09-16', 'periodo_hasta': '2026-10-16',
              'dudas': ['El monto de la boleta de agua (\$312.540) no se suma al costo del mes.'],
            },
          ],
          'archivos': ['a.pdf', 'b.jpg'], 'no_leidos': [], 'existentes': 1, 'total': 1,
        })));
    await api.cargar();
    tester.view.physicalSize = const Size(1080, 2400);
    tester.view.devicePixelRatio = 2.75;
    addTearDown(tester.view.reset);

    final clave = GlobalKey();
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(body: LecturaBoletas(key: clave, api: api)),
    ));
    // Simula que ya se eligieron archivos y se leyeron.
    final estado = clave.currentState as dynamic;
    await estado.probarConLectura(await api.leerBoletas([(bytes: [1], nombre: 'a.pdf')]));
    await tester.pumpAndSettle();
    final error = tester.takeException();
    expect(error, isNull, reason: (error as FlutterError?)?.toStringDeep());
    expect(find.text('Guardar 1 mes'), findsOneWidget);
  });
}
