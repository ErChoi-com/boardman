/* The registers of the STM32F072 that main.c uses, by their names in ST's reference manual RM0091. */
#pragma once
#include <stdint.h>
typedef volatile uint32_t reg;

typedef struct { reg MODER, OTYPER, OSPEEDR, PUPDR, IDR, ODR, BSRR, LCKR, AFRL, AFRH, BRR; } gpio_t;
#define GPIOA ((gpio_t *)0x48000000)
#define GPIOB ((gpio_t *)0x48000400)

typedef struct { reg CR, CFGR, CIR, APB2RSTR, APB1RSTR, AHBENR, APB2ENR, APB1ENR, BDCR, CSR, AHBRSTR, CFGR2, CFGR3, CR2; } rcc_t;
#define RCC ((rcc_t *)0x40021000)
#define RCC_AHBENR_GPIOAB (3u << 17)
#define RCC_APB2ENR_ADC (1u << 9)
#define RCC_APB2ENR_SPI1 (1u << 12)
#define RCC_APB2ENR_USART1 (1u << 14)
#define RCC_CR2_HSI14ON (1u << 0)
#define RCC_CR2_HSI14RDY (1u << 1)

typedef struct { reg ISR, IER, CR, CFGR1, CFGR2, SMPR, res0[2], TR, res1, CHSELR, res2[5], DR; } adc_t;
#define ADC ((adc_t *)0x40012400)
#define ADC_ISR_ADRDY (1u << 0)
#define ADC_ISR_EOC (1u << 2)
#define ADC_CR_ADEN (1u << 0)
#define ADC_CR_ADSTART (1u << 2)
#define ADC_CR_ADCAL (1u << 31)

typedef struct { reg CR1, CR2, CR3, BRR, GTPR, RTOR, RQR, ISR, ICR, RDR, TDR; } usart_t;
#define USART1 ((usart_t *)0x40013800)
#define USART_CR1_UE (1u << 0)
#define USART_CR1_RE (1u << 2)
#define USART_CR1_TE (1u << 3)
#define USART_ISR_RXNE (1u << 5)
#define USART_ISR_TXE (1u << 7)

typedef struct { reg CR1, CR2, SR, DR; } spi_t;
#define SPI1 ((spi_t *)0x40013000)
#define SPI_CR1_MSTR (1u << 2)
#define SPI_CR1_SPE (1u << 6)
#define SPI_CR1_SSI (1u << 8)
#define SPI_CR1_SSM (1u << 9)
#define SPI_CR2_8BIT (7u << 8)
#define SPI_CR2_FRXTH (1u << 12)
#define SPI_SR_RXNE (1u << 0)

typedef struct { reg KR, PR, RLR, SR; } iwdg_t;
#define IWDG ((iwdg_t *)0x40003000)

typedef struct { reg CTRL, LOAD, VAL; } systick_t;
#define SYSTICK ((systick_t *)0xE000E010)
#define SCB_AIRCR (*(reg *)0xE000ED0C)

_Static_assert(__builtin_offsetof(adc_t, DR) == 0x40 && __builtin_offsetof(usart_t, TDR) == 0x28 &&
               __builtin_offsetof(rcc_t, CR2) == 0x34 && __builtin_offsetof(gpio_t, BRR) == 0x28, "RM0091's register maps");
