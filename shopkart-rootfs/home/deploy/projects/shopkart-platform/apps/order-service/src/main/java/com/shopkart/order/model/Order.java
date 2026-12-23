package com.shopkart.order.model;

import java.time.Instant;

public record Order(String id, String userId, long amountCents, String status, Instant createdAt) {}
