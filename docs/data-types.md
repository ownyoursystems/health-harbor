# Data types

Only the types you select are collected. The app starts with four types switched on (steps, resting heart rate, HRV, sleep). On the "Choose data types" screen you can switch each type on or off, a whole group at once, or all and none, and a search field at the top finds a type by its name or its group. The main screen shows the selected types as one line, "Last 7 days", with the number of types that returned data; tap it to see each type. The app asks Apple Health for read access to the selected types only.

The catalog has 82 types that give 91 daily metrics. It is defined once, in `metrics.json`, which both the app and the receiver read.

**Activity**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Steps (default) | `steps` | count | sum |
| Walking and running distance | `distance_walking_running_km` | km | sum |
| Cycling distance | `distance_cycling_km` | km | sum |
| Swimming distance | `distance_swimming_m` | m | sum |
| Wheelchair distance | `distance_wheelchair_km` | km | sum |
| Wheelchair pushes | `wheelchair_pushes` | count | sum |
| Flights climbed | `flights_climbed` | count | sum |
| Active energy | `active_energy_kcal` | kcal | sum |
| Resting energy | `basal_energy_kcal` | kcal | sum |
| Exercise minutes | `exercise_min` | min | sum |
| Stand minutes | `stand_min` | min | sum |
| Move minutes | `move_min` | min | sum |
| Stand hours | `stand_hours` | count | number of events |
| Swimming strokes | `swimming_strokes` | count | sum |
| Time in daylight | `daylight_min` | min | sum |
| Cardio fitness (VO2 max) | `vo2max_ml_kg_min` | mL/kg/min | latest value |
| Walking speed | `walking_speed_kmh` | km/h | average |
| Walking step length | `walking_step_length_cm` | cm | average |
| Double support time | `walking_double_support_pct` | % | average |
| Walking asymmetry | `walking_asymmetry_pct` | % | average |
| Walking steadiness | `walking_steadiness_pct` | % | latest value |
| Six-minute walk distance | `six_minute_walk_m` | m | latest value |
| Stair speed up | `stair_ascent_speed_ms` | m/s | average |
| Stair speed down | `stair_descent_speed_ms` | m/s | average |
| Running speed | `running_speed_kmh` | km/h | average |
| Running power | `running_power_w` | W | average |
| Cycling speed | `cycling_speed_kmh` | km/h | average |
| Cycling power | `cycling_power_w` | W | average |
| Cycling cadence | `cycling_cadence_rpm` | per minute | average |
| Number of falls | `falls` | count | sum |

**Heart**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Resting heart rate (default) | `resting_hr_bpm` | per minute | average |
| HRV (SDNN) (default) | `hrv_sdnn_ms` | ms | average |
| Heart rate | `heart_rate_avg_bpm`, `heart_rate_min_bpm`, `heart_rate_max_bpm` | per minute | average, lowest, highest |
| Walking heart rate average | `walking_hr_avg_bpm` | per minute | average |
| Cardio recovery | `hr_recovery_1min_bpm` | per minute | average |
| AFib history (sensitive) | `afib_burden_pct` | % | average |
| Blood pressure, systolic | `bp_systolic_mmhg` | mmHg | average |
| Blood pressure, diastolic | `bp_diastolic_mmhg` | mmHg | average |
| High heart rate notifications | `high_hr_events` | count | number of events |
| Low heart rate notifications | `low_hr_events` | count | number of events |
| Irregular rhythm notifications (sensitive) | `irregular_rhythm_events` | count | number of events |

**Respiratory**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Respiratory rate | `respiratory_rate_bpm` | per minute | average |
| Blood oxygen | `spo2_avg_pct`, `spo2_min_pct` | % | average, lowest |
| Forced vital capacity | `fvc_l` | L | latest value |
| Forced expiratory volume, 1 s | `fev1_l` | L | latest value |
| Peak expiratory flow | `peak_flow_l_min` | L/min | latest value |
| Inhaler usage | `inhaler_uses` | count | sum |
| Breathing disturbances in sleep | `breathing_disturbances` | count | average |

**Body measurements**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Weight | `body_mass_kg` | kg | latest value |
| Body mass index | `bmi` | count | latest value |
| Body fat | `body_fat_pct` | % | latest value |
| Lean body mass | `lean_body_mass_kg` | kg | latest value |
| Height | `height_cm` | cm | latest value |
| Waist circumference | `waist_cm` | cm | latest value |
| Body temperature | `body_temperature_c` | deg C | average |
| Wrist temperature in sleep | `wrist_temperature_c` | deg C | average |
| Blood glucose (sensitive) | `blood_glucose_avg_mg_dl`, `blood_glucose_min_mg_dl`, `blood_glucose_max_mg_dl` | mg/dL | average, lowest, highest |

**Sleep**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Sleep (default) | `sleep_total_min`, `sleep_core_min`, `sleep_deep_min`, `sleep_rem_min`, `sleep_awake_min` | min | time asleep and per stage, overlaps counted once |

**Mindfulness**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Mindful minutes | `mindful_min` | min | minutes, overlaps counted once |

**Hearing**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Environmental sound level | `environmental_audio_db` | dB | average |
| Headphone audio level | `headphone_audio_db` | dB | average |

**Cycle tracking**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Menstrual flow (sensitive) | `menstrual_flow_level` | 0 to 3 | highest level of the day |
| Spotting (sensitive) | `intermenstrual_bleeding_events` | count | number of events |
| Basal body temperature (sensitive) | `basal_body_temperature_c` | deg C | average |

**Nutrition**

| Apple Health type | Metric names | Unit | One day is |
|---|---|---|---|
| Dietary energy | `dietary_energy_kcal` | kcal | sum |
| Protein | `protein_g` | g | sum |
| Carbohydrates | `carbs_g` | g | sum |
| Total fat | `fat_g` | g | sum |
| Saturated fat | `saturated_fat_g` | g | sum |
| Fiber | `fiber_g` | g | sum |
| Sugar | `sugar_g` | g | sum |
| Dietary cholesterol | `cholesterol_mg` | mg | sum |
| Sodium | `sodium_mg` | mg | sum |
| Potassium | `potassium_mg` | mg | sum |
| Calcium | `calcium_mg` | mg | sum |
| Iron | `iron_mg` | mg | sum |
| Magnesium | `magnesium_mg` | mg | sum |
| Vitamin C | `vitamin_c_mg` | mg | sum |
| Vitamin D | `vitamin_d_mcg` | mcg | sum |
| Water | `water_ml` | mL | sum |
| Caffeine | `caffeine_mg` | mg | sum |
| Alcoholic drinks (sensitive) | `alcoholic_drinks` | count | sum |

Notes on aggregation:

- Quantity types use HealthKit statistics queries with one bucket per day. HealthKit merges overlapping sources, so steps counted by both a phone and a watch are not added twice.
- Sleep and mindful minutes have no statistics query. The app merges overlapping samples itself: time covered by two sources is counted once.
- A night belongs to the day you wake up on. The sleep window for a day runs from 18:00 the evening before to 18:00 that day, in the phone's time zone. Every other type uses midnight to midnight.
- Percent values are stored as 0 to 100.
- Menstrual flow is stored as a level: 0 none, 1 light or unspecified, 2 medium, 3 heavy.
- A metric with no data is left out of the payload. It is never sent as zero.

## Not supported

| Apple Health data | Reason |
|---|---|
| Clinical records | Documents, not numbers. They need a separate entitlement and a stricter review. |
| ECG recordings, heartbeat series | Waveforms and beat-by-beat series, not one daily value. |
| Workouts and workout routes | Structured sessions, and routes contain location. Their energy, distance and minutes are covered by the activity types. |
| Audiograms, vision prescriptions | Structured test results, not one daily value. |
| State of Mind | Labels and associations behind a separate API. Not in this version. |
| Symptoms (about 40 types) | A severity per event, not a daily number. Not in this version. |
| Other cycle tracking entries (ovulation tests, cervical mucus, sexual activity, contraceptives, pregnancy, lactation) | Categorical and especially sensitive. Left out on purpose until there is a clear need. |
| Medications | Dose events with drug names, not a daily number. |
| Date of birth, sex, blood type and other characteristics | Identity data, not daily values. |
| Activity rings summary | Derived from active energy, exercise and stand data, which are covered. |
| Blood pressure and food correlations | Read as their separate values (systolic, diastolic, nutrients) instead. |
| Remaining quantity types (other micronutrients, UV exposure, insulin delivery and similar) | Not in the catalog yet. Each one is a single line in `metrics.json`. |
