/*
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef FREERTOS_CONFIG_H
#define FREERTOS_CONFIG_H

#include <stdint.h>

extern uint32_t SystemCoreClock;

#define configCPU_CLOCK_HZ                      SystemCoreClock
/* The tick comes from RTC1, not from SysTick, which stops while the CPU sleeps
 * (see vPortSetupTimerInterrupt in port/board.c). 32768 Hz / 32. */
#define configTICK_RATE_HZ                      1024
#define configTICK_TYPE_WIDTH_IN_BITS           TICK_TYPE_WIDTH_32_BITS
#define configUSE_PREEMPTION                    1
#define configUSE_TIME_SLICING                  1
#define configMAX_PRIORITIES                    8
#define configMINIMAL_STACK_SIZE                128     /* words; the idle task */
#define configMAX_TASK_NAME_LEN                 8
#define configIDLE_SHOULD_YIELD                 1

/* heap_3: FreeRTOS takes its memory from newlib's malloc, which NimBLE and
 * Mbed TLS use as well, so there is one heap. Its size is __HEAP_SIZE. */
#define configSUPPORT_DYNAMIC_ALLOCATION        1
#define configSUPPORT_STATIC_ALLOCATION         1
#define configKERNEL_PROVIDED_STATIC_MEMORY     1

#define configUSE_MUTEXES                       1
#define configUSE_RECURSIVE_MUTEXES             1
#define configUSE_COUNTING_SEMAPHORES           1
#define configUSE_TASK_NOTIFICATIONS            1
#define configUSE_TIMERS                        1
#define configTIMER_TASK_PRIORITY               (configMAX_PRIORITIES - 2)
#define configTIMER_QUEUE_LENGTH                32
#define configTIMER_TASK_STACK_DEPTH            256     /* words */

#define configUSE_IDLE_HOOK                     1
#define configUSE_TICK_HOOK                     0
#define configUSE_MALLOC_FAILED_HOOK            1
#define configCHECK_FOR_STACK_OVERFLOW          2

#define INCLUDE_vTaskDelay                      1
#define INCLUDE_vTaskDelete                     0
#define INCLUDE_vTaskSuspend                    1
#define INCLUDE_xTaskGetCurrentTaskHandle       1
#define INCLUDE_xTaskGetSchedulerState          1
#define INCLUDE_uxTaskGetStackHighWaterMark     1

/* Interrupt priorities: 0 highest to 7 lowest (3 bits). Interrupts that call
 * FreeRTOS must be 4..7; NimBLE's radio interrupt is 5, its timer, its random
 * numbers and our tick are 7. */
#define configPRIO_BITS                         3
#define configKERNEL_INTERRUPT_PRIORITY         (7 << (8 - configPRIO_BITS))
#define configMAX_SYSCALL_INTERRUPT_PRIORITY    (4 << (8 - configPRIO_BITS))

/* NimBLE's FreeRTOS layer enters critical sections from interrupts too, with
 * vPortEnterCritical(). That is sound here, because an interrupt that may call
 * it only ever starts while no critical section is open, but port.c has an
 * assertion against it. So port.c alone is built without assertions. */
#ifndef PORT_C_WITHOUT_ASSERT
void app_assert_failed(const char *file, int line);
#define configASSERT(x) do { if (!(x)) app_assert_failed(__FILE__, __LINE__); } while (0)
#endif

#define vPortSVCHandler                         SVC_Handler
#define xPortPendSVHandler                      PendSV_Handler

#endif /* FREERTOS_CONFIG_H */
