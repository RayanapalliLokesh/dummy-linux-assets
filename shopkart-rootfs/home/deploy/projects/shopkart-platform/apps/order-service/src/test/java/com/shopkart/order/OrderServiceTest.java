package com.shopkart.order;

import com.shopkart.order.service.OrderService;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class OrderServiceTest {
    @Test
    void placesOrder() {
        var svc = new OrderService();
        var o = svc.place("user00001", 1999);
        assertThat(o.status()).isEqualTo("PAID");
        assertThat(svc.find(o.id())).isPresent();
    }
}
