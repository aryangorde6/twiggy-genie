-- Once a day, forget what nobody can reach any more. The server runs this as the database's own superuser,
-- because the app's role sees one person's rows at a time.
BEGIN;

-- Test shoppers and guests have no log-in. When their last token has ended, nobody can be them again.
CREATE TEMP TABLE gone ON COMMIT DROP AS
SELECT u.id FROM users u
WHERE (u.is_eval OR u.email LIKE 'guest-%@guest.invalid')
  AND NOT EXISTS (SELECT FROM api_tokens t WHERE t.user_id = u.id AND t.expires_at > now() - interval '1 day')
  AND NOT EXISTS (SELECT FROM connections c JOIN connection_tokens t ON t.connection_id = c.id
                  WHERE c.user_id = u.id AND t.expires_at > now());

DELETE FROM messages WHERE user_id IN (SELECT id FROM gone);
DELETE FROM chats WHERE user_id IN (SELECT id FROM gone);
DELETE FROM group_items WHERE friend_id IN (
  SELECT f.id FROM group_friends f JOIN group_orders g ON g.id = f.group_id WHERE g.host_id IN (SELECT id FROM gone));
DELETE FROM group_friends WHERE group_id IN (SELECT id FROM group_orders WHERE host_id IN (SELECT id FROM gone));
DELETE FROM group_orders WHERE host_id IN (SELECT id FROM gone);
DELETE FROM order_events WHERE user_id IN (SELECT id FROM gone);
DELETE FROM order_items WHERE user_id IN (SELECT id FROM gone);
DELETE FROM orders WHERE user_id IN (SELECT id FROM gone);
DELETE FROM confirmations WHERE user_id IN (SELECT id FROM gone);
DELETE FROM cart_items WHERE user_id IN (SELECT id FROM gone);
DELETE FROM carts WHERE user_id IN (SELECT id FROM gone);
DELETE FROM second_steps WHERE user_id IN (SELECT id FROM gone);
DELETE FROM api_tokens WHERE user_id IN (SELECT id FROM gone);
DELETE FROM connection_tokens WHERE connection_id IN (SELECT id FROM connections WHERE user_id IN (SELECT id FROM gone));
DELETE FROM connections WHERE user_id IN (SELECT id FROM gone);
DELETE FROM users WHERE id IN (SELECT id FROM gone);

-- For everybody: what has ended and led to nothing.
DELETE FROM api_tokens WHERE expires_at < now() - interval '1 day';
DELETE FROM connection_tokens WHERE expires_at < now() - interval '1 day';
DELETE FROM connections c WHERE c.created_at < now() - interval '1 day'
  AND NOT EXISTS (SELECT FROM connection_tokens t WHERE t.connection_id = c.id);
DELETE FROM apps a WHERE a.created_at < now() - interval '40 days'
  AND NOT EXISTS (SELECT FROM connections c WHERE c.app_id = a.id);
DELETE FROM confirmations b WHERE b.expires_at < now() - interval '1 day'
  AND NOT EXISTS (SELECT FROM orders o WHERE o.user_id = b.user_id AND o.confirmation_id = b.id)
  AND NOT EXISTS (SELECT FROM chats c WHERE c.user_id = b.user_id AND c.pending_id = b.id);

COMMIT;
