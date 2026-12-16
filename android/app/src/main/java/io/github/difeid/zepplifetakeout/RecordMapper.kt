package io.github.difeid.zepplifetakeout

import androidx.health.connect.client.records.ActiveCaloriesBurnedRecord
import androidx.health.connect.client.records.BasalMetabolicRateRecord
import androidx.health.connect.client.records.BodyFatRecord
import androidx.health.connect.client.records.BodyWaterMassRecord
import androidx.health.connect.client.records.BoneMassRecord
import androidx.health.connect.client.records.DistanceRecord
import androidx.health.connect.client.records.ExerciseRoute
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.HeartRateRecord
import androidx.health.connect.client.records.HeightRecord
import androidx.health.connect.client.records.LeanBodyMassRecord
import androidx.health.connect.client.records.OxygenSaturationRecord
import androidx.health.connect.client.records.Record
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.records.WeightRecord
import androidx.health.connect.client.records.metadata.Device
import androidx.health.connect.client.records.metadata.Metadata
import androidx.health.connect.client.units.Energy
import androidx.health.connect.client.units.Length
import androidx.health.connect.client.units.Mass
import androidx.health.connect.client.units.Percentage
import androidx.health.connect.client.units.Power
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.ZoneOffset
import kotlin.reflect.KClass

/** All record types this app writes; used for permissions and deletion. */
val RECORD_TYPES: List<KClass<out Record>> = listOf(
    StepsRecord::class,
    DistanceRecord::class,
    ActiveCaloriesBurnedRecord::class,
    HeartRateRecord::class,
    RestingHeartRateRecord::class,
    SleepSessionRecord::class,
    OxygenSaturationRecord::class,
    WeightRecord::class,
    BodyFatRecord::class,
    LeanBodyMassRecord::class,
    BodyWaterMassRecord::class,
    BoneMassRecord::class,
    BasalMetabolicRateRecord::class,
    HeightRecord::class,
    ExerciseSessionRecord::class,
)

private val devices = HashMap<String, Device>()

private fun device(name: String): Device = devices.getOrPut(name) {
    if (name == "scale") {
        Device(type = Device.TYPE_SCALE)
    } else {
        Device(type = Device.TYPE_FITNESS_BAND, manufacturer = "Xiaomi", model = name)
    }
}

private fun JSONObject.metadata(): Metadata = Metadata.autoRecorded(
    device = device(optString("dev", "Mi Band")),
    clientRecordId = getString("id"),
    clientRecordVersion = optLong("v", 1),
)

private fun JSONObject.instant(key: String): Instant = Instant.ofEpochSecond(getLong(key))
private fun JSONObject.offset(): ZoneOffset = ZoneOffset.ofTotalSeconds(getInt("o"))

/** Start time of a line, used for date filtering. */
fun startEpoch(o: JSONObject): Long = if (o.has("s")) o.getLong("s") else o.getLong("time")

/** Rough size of a record, used to keep each insert call small. */
fun weight(o: JSONObject): Int = 1 +
    (o.optJSONArray("samples")?.length() ?: 0) +
    (o.optJSONArray("stages")?.length() ?: 0) * 2 +
    (o.optJSONArray("route")?.length() ?: 0) * 2

/** Converts one prepared JSON line into a Health Connect record. */
fun toRecord(o: JSONObject): Record {
    val md = o.metadata()
    val off = o.offset()
    return when (val t = o.getString("t")) {
        "steps" -> StepsRecord(
            startTime = o.instant("s"), startZoneOffset = off,
            endTime = o.instant("e"), endZoneOffset = off,
            count = o.getLong("count"), metadata = md,
        )
        "distance" -> DistanceRecord(
            startTime = o.instant("s"), startZoneOffset = off,
            endTime = o.instant("e"), endZoneOffset = off,
            distance = Length.meters(o.getDouble("m")), metadata = md,
        )
        "active_kcal" -> ActiveCaloriesBurnedRecord(
            startTime = o.instant("s"), startZoneOffset = off,
            endTime = o.instant("e"), endZoneOffset = off,
            energy = Energy.kilocalories(o.getDouble("kcal")), metadata = md,
        )
        "hr" -> {
            val arr = o.getJSONArray("samples")
            val samples = (0 until arr.length()).map {
                val s = arr.getJSONArray(it)
                HeartRateRecord.Sample(
                    time = Instant.ofEpochSecond(s.getLong(0)),
                    beatsPerMinute = s.getLong(1),
                )
            }
            HeartRateRecord(
                startTime = o.instant("s"), startZoneOffset = off,
                endTime = o.instant("e"), endZoneOffset = off,
                samples = samples, metadata = md,
            )
        }
        "rhr" -> RestingHeartRateRecord(
            time = o.instant("time"), zoneOffset = off,
            beatsPerMinute = o.getLong("bpm"), metadata = md,
        )
        "sleep" -> {
            val arr = o.getJSONArray("stages")
            val stages = (0 until arr.length()).map {
                val s = arr.getJSONArray(it)
                SleepSessionRecord.Stage(
                    startTime = Instant.ofEpochSecond(s.getLong(0)),
                    endTime = Instant.ofEpochSecond(s.getLong(1)),
                    stage = s.getInt(2),
                )
            }
            SleepSessionRecord(
                startTime = o.instant("s"), startZoneOffset = off,
                endTime = o.instant("e"), endZoneOffset = off,
                metadata = md, stages = stages,
            )
        }
        "spo2" -> OxygenSaturationRecord(
            time = o.instant("time"), zoneOffset = off,
            percentage = Percentage(o.getDouble("pct")), metadata = md,
        )
        "weight" -> WeightRecord(
            time = o.instant("time"), zoneOffset = off,
            weight = Mass.kilograms(o.getDouble("kg")), metadata = md,
        )
        "body_fat" -> BodyFatRecord(
            time = o.instant("time"), zoneOffset = off,
            percentage = Percentage(o.getDouble("pct")), metadata = md,
        )
        "lean_mass" -> LeanBodyMassRecord(
            time = o.instant("time"), zoneOffset = off,
            mass = Mass.kilograms(o.getDouble("kg")), metadata = md,
        )
        "body_water" -> BodyWaterMassRecord(
            time = o.instant("time"), zoneOffset = off,
            mass = Mass.kilograms(o.getDouble("kg")), metadata = md,
        )
        "bone_mass" -> BoneMassRecord(
            time = o.instant("time"), zoneOffset = off,
            mass = Mass.kilograms(o.getDouble("kg")), metadata = md,
        )
        "bmr" -> BasalMetabolicRateRecord(
            time = o.instant("time"), zoneOffset = off,
            basalMetabolicRate = Power.kilocaloriesPerDay(o.getDouble("kcal_day")), metadata = md,
        )
        "height" -> HeightRecord(
            time = o.instant("time"), zoneOffset = off,
            height = Length.meters(o.getDouble("m")), metadata = md,
        )
        "exercise" -> {
            val arr: JSONArray = o.optJSONArray("route") ?: JSONArray()
            val points = (0 until arr.length()).map {
                val p = arr.getJSONArray(it)
                ExerciseRoute.Location(
                    time = Instant.ofEpochSecond(p.getLong(0)),
                    latitude = p.getDouble(1),
                    longitude = p.getDouble(2),
                )
            }
            ExerciseSessionRecord(
                startTime = o.instant("s"), startZoneOffset = off,
                endTime = o.instant("e"), endZoneOffset = off,
                exerciseType = o.getInt("type"),
                title = o.optString("title").ifEmpty { null },
                exerciseRoute = if (points.isEmpty()) null else ExerciseRoute(points),
                metadata = md,
            )
        }
        else -> throw IllegalArgumentException("Unknown record type: $t")
    }
}
