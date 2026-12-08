"""Values frozen by the M3 grid studies (docs/multiphysics/VERIFICATION.md, "M3 benchmarks").

Changing anything here means a new grid study and a reviewed diff of VERIFICATION.md
(PROBLEMS.md, tolerance policy item 5).

* ``ORDER_BAND``: a quantity is taken to be in the asymptotic range when its three-grid observed
  order lies in this band (PROBLEMS.md, tolerance policy item 3). **Chosen**: the nominal order 2 of
  the schemes ± 0.5, wider than the analytic cases' 1.9–2.1 because benchmark quantities also carry
  interpolation and peak-location errors; frozen before the template checks used it.
* ``COARSE_CHECKS``: the fast CI regression on the coarsest grid of each template's study
  (``bench/multiphysics/m3_grid_study.py freeze``): ``(value, target, tolerance)`` per quantity, where
  the value is the study's own result (reproduced to round-off unless the numerics change), the
  target is the reference value (P1, P2) or the Richardson value (P3), and the tolerance is the
  study's coarse-grid GCI ``F_s |f₃ − f₂| rᵖ/(rᵖ − 1)`` plus the reference's e_ref.
"""

from __future__ import annotations

from typing import Any, Final

ORDER_BAND: Final = (1.5, 2.5)

COARSE_CHECKS: Final[dict[str, dict[str, Any]]] = {
    'p1-template': {"case": {'case': 'lid_driven_cavity', 'Re': 100, 'n': 16, 'u_lattice': 0.1}, "values": {
        'psi_min': (-0.10738372369670679, -0.1035212, 0.004895505803265165),
        'y_psi_min': (0.7315449197265621, 0.7373, 0.008786305146821605),
        'u_min': (-0.2280894705564095, -0.2140417, 0.017745954962748427),
        'y_u_min': (0.46501356038367553, 0.4585, 0.009427933823819096),
        'x_v_min': (0.798266584223368, 0.81006, 0.015919532063592954),
        'v_max': (0.19100598280432546, 0.179572814, 0.014314443962824316),
        'x_v_max': (0.22676897888390002, 0.23682, 0.013544401428290855),
        'u_centreline@0.1875': (-0.11157074735199365, -0.109816214, 0.0022514123708005803),
        'u_centreline@0.25': (-0.14550830926364797, -0.141930064, 0.004520563215956934),
        'u_centreline@0.3125': (-0.17894252481589856, -0.172712391, 0.007843753818069153),
        'u_centreline@0.375': (-0.2080931313211123, -0.198470859, 0.012106081550657748),
        'u_centreline@0.4375': (-0.226221249755227, -0.212962392, 0.01668032932895503),
        'u_centreline@0.5': (-0.22506858610713626, -0.2091491418, 0.0200551418742304),
        'u_centreline@0.5625': (-0.19808195955172647, -0.182080595, 0.020287621162126564),
        'u_centreline@0.625': (-0.1441635894119591, -0.131256301, 0.01671124715357905),
        'u_centreline@0.6875': (-0.06764815468580256, -0.060245594, 0.010558094318453726),
        'u_centreline@0.8125': (0.15302842771672984, 0.140425325, 0.015852777417307184),
        'u_centreline@0.875': (0.34122488345834145, 0.31055709, 0.038580008393614106),
        'u_centreline@0.9375': (0.6384792780547558, 0.597466694, 0.051893687669034974),
        'v_centreline@0.0625': (0.09844753273711146, 0.094807616, 0.0046633281628041595),
        'v_centreline@0.125': (0.15911619766068225, 0.149243, 0.012475520036828355),
        'v_centreline@0.1875': (0.18463752337149947, 0.174342933, 0.012994172370642017),
        'v_centreline@0.25': (0.1871720779584014, 0.179243328, 0.009972955601744419),
        'v_centreline@0.3125': (0.17289578850011011, 0.169132064, 0.004756458068374112),
        'v_centreline@0.4375': (0.10354382006771332, 0.1087758646, 0.007005818413670945),
        'v_centreline@0.5': (0.047514394234210305, 0.057536559, 0.01283072524729051),
        'v_centreline@0.5625': (-0.02188481391256828, -0.007748504, 0.017868642955645445),
        'v_centreline@0.625': (-0.09986503921477757, -0.084066715, 0.01988398873051015),
        'v_centreline@0.6875': (-0.17540408374150235, -0.163010143, 0.01562341155390863),
        'v_centreline@0.75': (-0.23068058657788165, -0.227827313, 0.003726944849616939),
        'v_centreline@0.8125': (-0.2447597069700055, -0.253768577, 0.012043201381450892),
        'v_centreline@0.875': (-0.20541111214946856, -0.218690812, 0.018428912045140595),
        'v_centreline@0.9375': (-0.11724801772374585, -0.12331817, 0.00992810920321388),
    }},
    'p2-template': {"case": {'case': 'heated_cavity', 'Ra': 10000.0, 'n': 16, 'u_lattice': 0.1}, "values": {
        'Nu_bar': (2.208470771491794, 2.243, 0.049931663883553475),
        'Nu_half': (2.2084707717145107, 2.243, 0.04993169950840151),
        'Nu_0': (2.208470741375421, 2.238, 0.049921083787808795),
        'u_max': (16.152067634662533, 16.178, 0.08095388925727336),
        'y_u_max': (0.8159112931725814, 0.823, 0.01109723427853801),
        'w_max': (18.951079288943642, 19.617, 0.8674039701333812),
        'x_w_max': (0.13381267351875178, 0.119, 0.018336644163385932),
    }},
    'p3-template': {"case": {'case': 'channel_reaction', 'Re': 10, 'Sc': 10, 'Da': 1, 'n': 8, 'u_lattice': 0.05}, "values": {
        'mixing_index': (0.79785394077488, 0.8077298325779153, 0.012344864753794146),
        'conversion': (0.5811337001799723, 0.6113438546599256, 0.03776269309994159),
        'pressure_drop': (27.513579845406454, 23.362612703544066, 5.188708927327984),
        'outlet_mean_concentration': (0.16847947548245545, 0.18670683122860707, 0.022784194682689534),
    }},
}
