-- The randomized comparison uses assignment. Attribution is for media reporting.
CREATE TEMP VIEW clean_events AS
SELECT DISTINCT event_id, user_id, event_type, event_at FROM events;

CREATE TEMP VIEW matured_assignments AS
SELECT a.*, CAST(assigned_at AS DATE) + booking_days + cancellation_days <= as_of AS mature
FROM assignments a CROSS JOIN settings
WHERE CAST(assigned_at AS DATE) <= as_of;

CREATE TEMP VIEW eligible_bookings AS
SELECT b.*, a.arm, a.market, a.device, a.assigned_at,
       COALESCE(b.canceled_at <= b.booked_at + cancellation_days * INTERVAL '1 day', false) AS canceled
FROM bookings b JOIN matured_assignments a USING (user_id) CROSS JOIN settings
WHERE a.mature AND b.booked_at >= a.assigned_at
  AND b.booked_at < a.assigned_at + booking_days * INTERVAL '1 day';

CREATE TEMP VIEW attributed_bookings AS
SELECT b.*, e.event_id AS click_id, CAST(e.event_at AS DATE) AS click_day
FROM eligible_bookings b
LEFT JOIN clean_events e ON e.user_id = b.user_id AND e.event_type = 'click'
  AND e.event_at >= b.assigned_at AND e.event_at <= b.booked_at
  AND e.event_at > b.booked_at - INTERVAL '7 days'
QUALIFY ROW_NUMBER() OVER (
  PARTITION BY booking_id ORDER BY e.event_at DESC NULLS LAST, e.event_id ASC
) = 1;

CREATE TEMP VIEW cohort_daily AS
WITH user_bookings AS (
  SELECT user_id, BOOL_OR(NOT canceled) AS confirmed,
         COUNT(*) AS bookings, COUNT(*) FILTER (WHERE canceled) AS cancellations
  FROM eligible_bookings GROUP BY user_id
)
SELECT CAST(a.assigned_at AS DATE) AS day, a.arm, a.market, a.device,
       COUNT(*) AS assigned, COUNT(*) FILTER (WHERE a.mature) AS mature,
       COUNT(*) FILTER (WHERE a.mature AND b.confirmed) AS bookers,
       COALESCE(SUM(b.bookings), 0)::BIGINT AS bookings,
       COALESCE(SUM(b.cancellations), 0)::BIGINT AS cancellations
FROM matured_assignments a LEFT JOIN user_bookings b USING (user_id)
GROUP BY ALL;

CREATE TEMP VIEW media_daily AS
WITH ad AS (
  SELECT CAST(e.event_at AS DATE) AS day, a.arm, a.market, a.device,
         COUNT(*) FILTER (WHERE e.event_type = 'impression') AS impressions,
         COUNT(*) FILTER (WHERE e.event_type = 'click') AS clicks
  FROM clean_events e JOIN assignments a USING (user_id) CROSS JOIN settings
  WHERE CAST(e.event_at AS DATE) <= as_of GROUP BY ALL
), outcomes AS (
  SELECT click_day AS day, arm, market, device,
         COUNT(*) FILTER (WHERE NOT canceled) AS confirmed_bookings
  FROM attributed_bookings WHERE click_id IS NOT NULL GROUP BY ALL
)
SELECT day, arm, market, device, COALESCE(impressions, 0) AS impressions,
       COALESCE(clicks, 0) AS clicks, spend_cents, COALESCE(confirmed_bookings, 0) AS confirmed_bookings
FROM ad FULL JOIN (SELECT spend.* FROM spend CROSS JOIN settings WHERE day <= as_of) spend
  USING (day, arm, market, device)
FULL JOIN outcomes USING (day, arm, market, device);
