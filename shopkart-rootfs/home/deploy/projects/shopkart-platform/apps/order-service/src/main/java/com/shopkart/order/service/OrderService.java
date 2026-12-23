package com.shopkart.order.service;

import com.shopkart.order.model.Order;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

import java.time.Instant;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;

@Service
public class OrderService {
    private static final Logger log = LoggerFactory.getLogger(OrderService.class);
    private final Map<String, Order> orders = new ConcurrentHashMap<>();

    public Order place(String userId, long amountCents) {
        // FAULT INJECTION for practice: env CHAOS_FAIL_RATE=0.2 makes 20% of orders fail
        double failRate = Double.parseDouble(System.getenv().getOrDefault("CHAOS_FAIL_RATE", "0"));
        if (Math.random() < failRate) {
            log.error("Payment failed userId={} amountCents={} (chaos)", userId, amountCents);
            throw new IllegalStateException("payment-service unavailable");
        }
        Order o = new Order("ORD-" + UUID.randomUUID().toString().substring(0, 8), userId, amountCents, "PAID", Instant.now());
        orders.put(o.id(), o);
        log.info("Order placed orderId={} userId={} amountCents={}", o.id(), userId, amountCents);
        return o;
    }

    public Optional<Order> find(String id) {
        return Optional.ofNullable(orders.get(id));
    }
}
