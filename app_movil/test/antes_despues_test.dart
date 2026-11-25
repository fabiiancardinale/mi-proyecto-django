import 'package:ematel_app/api/modelos.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('lee la comparativa antes/después del panel', () {
    final ad = AntesDespues.desdeJson({
      'estado': 'ok',
      'fecha': '2026-05-10',
      'medidas': {
        'gas': {'meses': 2, 'antes': 300, 'despues': 250.5, 'variacion': -16.5},
      },
      'pares': [
        {'mes': 'Jun', 'anio_antes': 2025, 'anio_despues': 2026, 'gas': [200, 150], 'costo': [null, 900], 'agua': [null, null]},
      ],
      'texto': ['uno', 'dos'],
    });
    expect(ad.fecha, DateTime(2026, 5, 10));
    expect(ad.medidas['gas']!.despues, 250.5);
    expect(ad.pares.single.gas, (200.0, 150.0));
    expect(ad.pares.single.costo, (null, 900.0));
    expect(ad.texto, ['uno', 'dos']);
  });

  test('sin fecha no trae pares', () {
    final ad = AntesDespues.desdeJson({'estado': 'sin_fecha', 'fecha': null});
    expect(ad.estado, 'sin_fecha');
    expect(ad.pares, isEmpty);
  });
}
